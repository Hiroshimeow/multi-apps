import sys
import os
import time
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from ..core import AppController
from .input import KeyInput

console = Console()


class InteractiveMenu:
    def __init__(self, controller: AppController):
        self.controller = controller
        self.selected_apps = set()
        self.cursor_index = 0

        apps = self.controller.list_apps()
        for app in apps:
            if app["enabled"]:
                self.selected_apps.add(app["name"])

    def _build_entries(self):
        apps = self.controller.list_apps()
        app_ids = tuple(str(app.get("id") or app["name"]) for app in apps)
        snapshot = self.controller.get_status_snapshot(app_ids)
        entries = []
        for app in apps:
            app_id = str(app.get("id") or app["name"])
            status_info = snapshot.get(app_id, {"status": "STOPPED", "instances": 0})
            runs = status_info.get("runs") or []
            if app.get("multi_run") and len(runs) > 1:
                for idx, run in enumerate(runs, start=1):
                    entries.append(
                        {
                            "app": app,
                            "name": app["name"],
                            "display_name": f"{app['name']} #{idx}",
                            "status_info": run,
                            "run_id": run.get("run_id"),
                        }
                    )
            else:
                entries.append(
                    {
                        "app": app,
                        "name": app["name"],
                        "display_name": app["name"],
                        "status_info": status_info,
                        "run_id": status_info.get("run_id")
                        if status_info.get("status") != "STOPPED"
                        else None,
                    }
                )
        return entries

    def run(self):
        with KeyInput() as key_input:
            while True:
                entries = self._build_entries()
                if entries:
                    self.cursor_index = max(0, min(self.cursor_index, len(entries) - 1))
                else:
                    self.cursor_index = 0
                self._render(entries)
                key = key_input.get_key()

                if key == "q" or key == "CTRL_C":
                    break
                elif key == "UP":
                    self.cursor_index = max(0, self.cursor_index - 1)
                elif key == "DOWN":
                    self.cursor_index = min(max(0, len(entries) - 1), self.cursor_index + 1)
                elif key == "SPACE":
                    self._toggle_current(entries)
                elif key == "s":
                    self._action_start()
                elif key == "t":
                    self._action_stop(entries)
                elif key == "r":
                    self._action_restart()
                elif key == "a":
                    self._select_all()
                elif key == "x":
                    self._action_stop_all()
                elif key == "ENTER":
                    self._toggle_current(entries)

    def _render(self, entries=None):
        print("\033[H\033[J", end="")
        if entries is None:
            entries = self._build_entries()

        table = Table(title="Multi-Run Apps Manager", expand=True, box=None)
        table.add_column("", justify="center", width=3)
        table.add_column("Sel", justify="center", width=3)
        table.add_column("App Name", style="bold white")
        table.add_column("Command", style="magenta", max_width=40)
        table.add_column("Status", justify="center")
        table.add_column("PID / Session", style="blue")

        for idx, entry in enumerate(entries):
            app = entry["app"]
            name = entry["name"]
            display_name = entry["display_name"]
            status_info = entry["status_info"]

            cursor = ">" if idx == self.cursor_index else " "
            style = "bold yellow" if idx == self.cursor_index else ""

            selected = "[x]" if name in self.selected_apps else "[ ]"
            sel_style = "bold cyan" if name in self.selected_apps else "white"

            status_text = status_info.get("status", "UNKNOWN")
            pid = status_info.get("pid")
            session_name = (
                f"PID {pid}"
                if pid
                else status_info.get("session", "-")
            )

            if status_text == "RUNNING":
                uptime = status_info.get("uptime") or "RUNNING"
                status_display = f"[green]● {uptime}[/]"
            elif status_text == "STOPPED":
                status_display = "[dim white]○ STOPPED[/]"
            else:
                status_display = f"[yellow]{status_text}[/]"

            table.add_row(
                cursor,
                f"[{sel_style}]{selected}[/]",
                display_name,
                app["command"],
                status_display,
                str(session_name),
                style=style,
            )

        console.print(table)

        actions = (
            "[bold green][S] Start[/]  "
            "[bold yellow][T] Stop[/]  "
            "[bold blue][R] Restart[/]  "
            "[bold cyan][Space] Toggle[/]  "
            "[bold magenta][X] Stop All[/]  "
            "[bold red][Q] Quit[/]"
        )
        console.print(Panel(actions, title="Actions", border_style="dim"))

    def _toggle_current(self, entries=None):
        if entries is None:
            entries = self._build_entries()
        if not entries:
            return
        idx = min(self.cursor_index, len(entries) - 1)
        name = entries[idx]["name"]
        if name in self.selected_apps:
            self.selected_apps.remove(name)
        else:
            self.selected_apps.add(name)

    def _select_all(self):
        apps = self.controller.list_apps()
        for app in apps:
            self.selected_apps.add(app["name"])

    def _action_start(self):
        self._show_message("Starting selected apps...")
        for app_name in self.selected_apps:
            self.controller.start_app(app_name, wait_for_ready=True)
        time.sleep(1)

    def _action_stop(self, entries=None):
        self._show_message("Stopping selected apps...")
        if entries and 0 <= self.cursor_index < len(entries):
            current = entries[self.cursor_index]
            if current.get("run_id") and current["app"].get("multi_run"):
                self.controller.stop_app(current["name"], run_id=current["run_id"])
                time.sleep(1)
                return
        for app_name in self.selected_apps:
            self.controller.stop_app(app_name)
        time.sleep(1)

    def _action_restart(self):
        self._show_message("Restarting selected apps...")
        for app_name in self.selected_apps:
            self.controller.stop_app(app_name)
            time.sleep(0.5)
            self.controller.start_app(app_name, wait_for_ready=True)
        time.sleep(1)

    def _action_stop_all(self):
        self._show_message("Stopping ALL apps...")
        self.controller.stop_all()
        time.sleep(1)

    def _show_message(self, msg):
        print(f"\n[INFO] {msg}")
