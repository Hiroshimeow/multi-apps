#!/usr/bin/env python3
import argparse
import sys
import time
from lib.core import AppController
from lib.utils import is_windows, print_error, print_success


def main():
    parser = argparse.ArgumentParser(description="Multi-Run Apps Manager")
    parser.add_argument(
        "command",
        nargs="?",
        choices=["start", "stop", "restart", "status", "list", "cleanup"],
        help="Command to execute",
    )
    parser.add_argument("apps", nargs="*", help="App names to apply command to")
    parser.add_argument(
        "--all", "-a", action="store_true", help="Apply to all enabled apps"
    )
    parser.add_argument("--config", "-c", help="Path to config file")
    parser.add_argument(
        "--run-id",
        help="Target a specific run_id when stopping a multi_run application",
    )
    parser.add_argument(
        "--keep",
        type=int,
        default=50,
        help="Number of historical records per app to keep during cleanup (default: 50)",
    )
    parser.add_argument(
        "--delete-logs",
        action="store_true",
        help="Also delete log files of pruned historical records during cleanup",
    )

    args = parser.parse_args()

    controller = AppController(args.config)

    # 1. Interactive Mode
    if not args.command:
        if is_windows():
            print_error("Interactive TUI mode is only supported on Linux terminals.")
            sys.exit(1)
        from lib.tui.menu import InteractiveMenu

        menu = InteractiveMenu(controller)
        menu.run()
        return

    # 2. CLI Mode
    if args.command == "list":
        for app in controller.list_apps():
            multi_badge = " [multi_run]" if app.get("multi_run") else ""
            print(f"- {app['name']}{multi_badge}: {app['command']}")
        return

    if args.command == "cleanup":
        removed = controller.cleanup_history(
            keep_per_app=args.keep,
            delete_logs=args.delete_logs,
        )
        print_success(f"Cleaned up {removed} old runtime record(s).")
        return

    if args.command == "status":
        apps = controller.list_apps()
        app_ids = tuple(str(app.get("id") or app["name"]) for app in apps)
        snapshot = controller.get_status_snapshot(app_ids)
        for app, app_id in zip(apps, app_ids):
            status = snapshot.get(app_id, {"status": "STOPPED", "instances": 0})
            runs = status.get("runs") or []
            if app.get("multi_run") and runs:
                print(
                    f"{app['name']}: {status.get('status', 'UNKNOWN')} ({len(runs)} instances)"
                )
                for idx, run in enumerate(runs, start=1):
                    print(
                        f"  #{idx} [run_id={run.get('run_id') or '-'} pid={run.get('pid', '-')}] "
                        f"{run.get('status', 'UNKNOWN')} ({run.get('uptime', '-')})"
                    )
            else:
                print(
                    f"{app['name']}: {status.get('status', 'UNKNOWN')} {status.get('session', '')}".rstrip()
                )
        return

    if args.command == "stop" and args.run_id and not args.apps and not args.all:
        if not controller.stop_run(args.run_id):
            sys.exit(1)
        return

    # Action Commands
    target_apps = []
    if args.all:
        target_apps = [app["name"] for app in controller.list_apps() if app["enabled"]]
    elif args.apps:
        target_apps = args.apps
    else:
        print("Please specify app names or use --all")
        sys.exit(1)

    action_failed = False
    for app_name in target_apps:
        if args.command == "start":
            if not controller.start_app(app_name, wait_for_ready=True):
                action_failed = True
        elif args.command == "stop":
            if not controller.stop_app(app_name, run_id=args.run_id):
                action_failed = True
        elif args.command == "restart":
            if args.run_id:
                # An explicit run-id must use its saved command/args and must
                # never touch another multi_run child.
                restarted = controller.restart_run(app_name, args.run_id)
            else:
                status = controller.get_app_status(app_name).get("status")
                if status in {"STOPPED", "FAILED"}:
                    restarted = controller.start_app(app_name, wait_for_ready=True)
                else:
                    # Never launch a replacement if Stop failed or the run
                    # is ORPHANED/uncertain. A fixed sleep does not verify it.
                    stopped = controller.stop_app(app_name)
                    restarted = (
                        controller.start_app(app_name, wait_for_ready=True)
                        if stopped else False
                    )
            if not restarted:
                action_failed = True

    if action_failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
