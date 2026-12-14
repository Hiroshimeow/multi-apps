from .config import ConfigManager
from .profile_store import save_launch_profile as persist_launch_profile
from .profile_policy import profile_auto_start
from .runners.command_runner import CommandRunner
from .session.subprocess_session import SubprocessSessionManager
from .session.tmux_session import TmuxSessionManager
from .utils import is_linux, print_error, print_success, print_warning


class AppController:
    def __init__(self, config_path=None):
        self.config_manager = ConfigManager(config_path)
        self.config = self.config_manager.config
        self.session_manager = self._init_session_manager()

    def _init_session_manager(self):
        session_type = self.config_manager.get_global("session", "subprocess")
        if is_linux() and session_type == "tmux":
            return TmuxSessionManager(self.config["global"])
        return SubprocessSessionManager(self.config["global"])

    def _get_runner(self, app_config, args_override=None):
        runtime_config = dict(app_config)
        if args_override is not None:
            runtime_config["args"] = CommandRunner.normalize_args(args_override)
        return CommandRunner(runtime_config, self.config["global"])

    def list_apps(self):
        return self.config_manager.get_apps()

    def get_app_workdir(self, app_name):
        app = self.config_manager.get_app(app_name)
        return app.get("path") if app else None

    def get_status_snapshot(self, app_ids=None):
        apps = self.config_manager.get_apps()
        by_name = {str(app["name"]): app for app in apps}
        by_id = {str(app.get("id") or app["name"]): app for app in apps}
        requested = tuple(
            dict.fromkeys(
                str(value)
                for value in (by_id.keys() if app_ids is None else app_ids)
            )
        )

        mappings = []
        for value in requested:
            app = by_id.get(value) or by_name.get(value)
            if app is None:
                mappings.append((value, value))
                continue
            stable_id = str(app.get("id") or app["name"])
            mappings.append((stable_id, str(self._session_key(app))))

        backend_keys = tuple(dict.fromkeys(key for _stable_id, key in mappings))
        raw = self.session_manager.get_status_snapshot(backend_keys)
        default = {"status": "STOPPED", "instances": 0}
        return {
            stable_id: dict(raw.get(backend_key) or default)
            for stable_id, backend_key in mappings
        }

    def get_app_status(self, app_name):
        app = self.config_manager.get_app(app_name) or self.config_manager.get_app_by_id(app_name)
        if not app:
            return {"status": "STOPPED", "instances": 0}
        stable_id = str(app.get("id") or app["name"])
        return self.get_status_snapshot((stable_id,)).get(
            stable_id,
            {"status": "STOPPED", "instances": 0},
        )

    def get_app_runs(self, app_name):
        status = self.get_app_status(app_name)
        runs = status.get("runs")
        if isinstance(runs, list):
            return list(runs)
        if status.get("status", "STOPPED") not in {"STOPPED", "FAILED"}:
            return [dict(status)]
        return []

    def reconcile(self):
        reconcile = getattr(self.session_manager, "reconcile", None)
        if callable(reconcile):
            reconcile()

    def cleanup_history(self, *, keep_per_app=50, delete_logs=False):
        prune = getattr(self.session_manager, "prune_history", None)
        if callable(prune):
            return prune(keep_per_app=keep_per_app, delete_logs=delete_logs)
        return 0

    def save_launch_profile(self, app_name, args, auto_start, profile_id=None):
        app = self.config_manager.get_app(app_name) or self.config_manager.get_app_by_id(app_name)
        if not app:
            raise ValueError(f"App {app_name!r} not found")
        saved, profiles = persist_launch_profile(
            self.config_manager.config_path,
            str(app["id"]), args=args, auto_start=auto_start, profile_id=profile_id,
        )
        # Keep current AppManager references up to date without touching processes.
        app["profiles"] = profiles
        return saved, profiles

    def should_auto_start(self, app_name):
        app = self.config_manager.get_app(app_name)
        if not app or not app.get("enabled", True):
            return False
        if app.get("profiles"):
            return any(
                profile_auto_start(profile, app["auto_start"])
                for profile in app["profiles"]
            )
        if not app.get("auto_start", False):
            return False
        return self.get_app_status(app_name).get("status") in {"STOPPED", "FAILED"}

    def start_app(self, app_name, *, wait_for_ready=True, args_override=None):
        app = self.config_manager.get_app(app_name) or self.config_manager.get_app_by_id(app_name)
        if not app:
            print_error(f"App '{app_name}' not found.")
            return False

        try:
            runner = self._get_runner(app, args_override=args_override)
            if isinstance(self.session_manager, SubprocessSessionManager):
                success, message = self.session_manager.start(
                    runner,
                    wait_for_ready=wait_for_ready,
                )
            else:
                success, message = self.session_manager.start(runner)
        except Exception as exc:
            print_error(f"Error starting '{app['name']}': {exc}")
            return False

        if success:
            print_success(f"Started '{app['name']}': {message}")
            return True

        print_error(f"Failed to start '{app['name']}': {message}")
        return False

    def recover_orphaned_run(self, app_name, run_id):
        """Recover one orphan only after matching ownership and process identities."""
        app = self.config_manager.get_app(app_name) or self.config_manager.get_app_by_id(app_name)
        if not app or not isinstance(self.session_manager, SubprocessSessionManager):
            return False, "Recovery requires a known subprocess app"
        record = self.session_manager.registry.load(str(run_id))
        if record is None or record.app_id != str(app["id"]):
            return False, "Recovery target does not belong to this app"
        return self.session_manager.recover_orphaned_run(record.run_id)

    def restart_run(self, app_name, run_id):
        """Restart one recorded run using its persisted command and runtime settings."""
        app = self.config_manager.get_app(app_name) or self.config_manager.get_app_by_id(
            app_name
        )
        if not app:
            print_warning(
                f"Could not restart run '{run_id}': app not found."
            )
            return False
        if not isinstance(self.session_manager, SubprocessSessionManager):
            print_warning("Per-run restart is only supported in subprocess mode.")
            return False

        record = self.session_manager.registry.load(str(run_id))
        expected_app_id = str(app.get("id") or app["name"])
        if record is None or record.app_id != expected_app_id:
            print_warning(
                f"Could not restart run '{run_id}': run does not belong to "
                f"'{app['name']}'."
            )
            return False

        stopped, message = self.session_manager.stop_run(record.run_id)
        if not stopped:
            print_warning(f"Could not restart '{app['name']}': {message}")
            return False

        runtime_config = dict(app)
        runtime_config.update(
            path=record.path,
            command=record.command,
            args=list(record.args),
            environment=record.environment,
            close_timeout=record.close_timeout,
            multi_run=bool(app.get("multi_run", False)),
        )
        try:
            runner = CommandRunner(runtime_config, self.config["global"])
            success, start_message = self.session_manager.start(
                runner,
                wait_for_ready=False,
            )
        except Exception as exc:
            print_error(f"Error restarting '{app['name']}': {exc}")
            return False
        if success:
            print_success(f"Restarted '{app['name']}': {start_message}")
            return True
        print_error(f"Failed to restart '{app['name']}': {start_message}")
        return False

    def stop_run(self, run_id):
        stop_run_fn = getattr(self.session_manager, "stop_run", None)
        if not callable(stop_run_fn):
            print_warning("Per-run stop is only supported in subprocess mode.")
            return False
        success, message = stop_run_fn(run_id)
        if success:
            print_success(f"Stopped run '{run_id}': {message}")
        else:
            print_warning(f"Could not stop run '{run_id}': {message}")
        return success

    def stop_app(self, app_name, *, run_id=None):
        app = self.config_manager.get_app(app_name) or self.config_manager.get_app_by_id(app_name)
        if not app:
            print_warning(f"Could not stop '{app_name}': app not found.")
            return False
        key = self._session_key(app)
        if run_id is not None:
            if not isinstance(self.session_manager, SubprocessSessionManager):
                print_warning("Per-run stop is only supported in subprocess mode.")
                return False
            success, message = self.session_manager.stop(key, run_id=run_id)
            target_label = f"{app['name']} (run {str(run_id)[:8]})"
        else:
            success, message = self.session_manager.stop(key)
            target_label = app["name"]
        if success:
            print_success(f"Stopped '{target_label}': {message}")
        else:
            print_warning(f"Could not stop '{target_label}': {message}")
        return success

    def start_all(self, *, wait_for_ready=True):
        for app in self.config_manager.get_apps(enabled_only=True):
            self.start_app(app["name"], wait_for_ready=wait_for_ready)

    def stop_all(self):
        for app in self.config_manager.get_apps(enabled_only=True):
            self.stop_app(app["name"])

    def _session_key(self, app):
        if isinstance(self.session_manager, SubprocessSessionManager):
            return app["id"]
        return app["name"]
