#!/usr/bin/env python3
"""SCNet2API Hub installer.

Default target: %LOCALAPPDATA%\\Programs\\SCNet2API
The installed gateway runs as a windowed executable and is registered to start
silently at logon through HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import winreg
from pathlib import Path

APP_NAME = "SCNet2API Hub"
APP_KEY = "SCNet2API Hub"
VERSION = "0.1.0"
EXE_NAME = "scnet2api-hub.exe"


def resource_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def bundled_exe() -> Path:
    here = resource_root()
    candidates = [here / EXE_NAME, here / "dist" / EXE_NAME, here.parent / "dist" / EXE_NAME]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("找不到 scnet2api-hub.exe，请先构建网关程序。")


def default_target() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Programs" / "SCNet2API"


def startup_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            winreg.QueryValueEx(key, APP_KEY)
            return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_startup(exe_path: Path, enabled: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
        if enabled:
            winreg.SetValueEx(key, APP_KEY, 0, winreg.REG_SZ, '"%s"' % exe_path)
        else:
            try:
                winreg.DeleteValue(key, APP_KEY)
            except FileNotFoundError:
                pass


def port_in_use(port: int = 8791) -> bool:
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.25)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def launch_gateway(exe_path: Path) -> bool:
    if port_in_use(8791):
        return False
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent), creationflags=flags)
        return True
    except Exception:
        return False


def install(target: Path, autostart: bool = True, launch: bool = True) -> tuple[bool, str]:
    src = bundled_exe()
    target.mkdir(parents=True, exist_ok=True)
    dest = target / EXE_NAME
    try:
        if dest.resolve() != src.resolve():
            # A running gateway locks the executable on Windows; stop it first.
            if port_in_use(8791):
                subprocess.run(["taskkill", "/F", "/IM", EXE_NAME], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                time.sleep(0.6)
            shutil.copy2(src, dest)
    except Exception as exc:
        return False, "安装失败：%s" % exc
    set_startup(dest, autostart)
    write_uninstaller(target)
    if launch:
        launch_gateway(dest)
    return True, "已安装到 %s" % target


def write_uninstaller(target: Path) -> None:
    bat = target / "uninstall.bat"
    content = (
        "@echo off\r\n"
        "taskkill /F /IM scnet2api-hub.exe >nul 2>&1\r\n"
        "reg delete \"HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run\" /v \"SCNet2API Hub\" /f >nul 2>&1\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        "cd /d \"%%~dp0\"\r\n"
        "cd ..\r\n"
        "rmdir /s /q \"%s\"\r\n"
    ) % target
    try:
        bat.write_text(content, encoding="utf-8", newline="")
    except Exception:
        pass


def uninstall(target: Path) -> tuple[bool, str]:
    try:
        subprocess.run(["taskkill", "/F", "/IM", EXE_NAME], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass
    set_startup(target / EXE_NAME, False)
    time.sleep(0.5)
    try:
        shutil.rmtree(target)
    except Exception as exc:
        return False, "卸载失败：%s" % exc
    return True, "已卸载"


def _arg_value(name: str) -> str | None:
    args = sys.argv[1:]
    if name in args:
        idx = args.index(name)
        if idx + 1 < len(args):
            return args[idx + 1]
    return None


def run_silent() -> int:
    target = Path(_arg_value("--target") or default_target())
    autostart = "--no-autostart" not in sys.argv
    launch = "--no-launch" not in sys.argv
    ok, msg = install(target, autostart=autostart, launch=launch)
    return 0 if ok else 1


def run_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("%s 安装程序" % APP_NAME)
    root.geometry("620x360")
    root.resizable(False, False)

    frame = ttk.Frame(root, padding=22)
    frame.pack(fill="both", expand=True)

    ttk.Label(frame, text=APP_NAME, font=("Segoe UI", 16, "bold")).pack(anchor="w")
    ttk.Label(frame, text="SCNet OpenAI 兼容网关 · 版本 %s" % VERSION, foreground="#6d6760").pack(anchor="w", pady=(4, 16))

    ttk.Label(frame, text="安装目录").pack(anchor="w")
    path_var = tk.StringVar(value=str(default_target()))
    path_row = ttk.Frame(frame)
    path_row.pack(fill="x", pady=(4, 14))
    entry = ttk.Entry(path_row, textvariable=path_var)
    entry.pack(side="left", fill="x", expand=True)

    def choose_dir() -> None:
        chosen = filedialog.askdirectory(initialdir=path_var.get() or str(Path.home()))
        if chosen:
            path_var.set(chosen)

    ttk.Button(path_row, text="浏览…", command=choose_dir).pack(side="left", padx=(8, 0))

    auto_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(frame, text="开机静默自启（推荐）", variable=auto_var).pack(anchor="w", pady=(2, 2))
    ttk.Checkbutton(frame, text="安装完成后立即启动网关", variable=launch_var).pack(anchor="w", pady=(0, 14))

    info = ttk.Label(
        frame,
        text="安装后访问 http://127.0.0.1:8791/ 打开看板；网关以无窗口方式在后台运行。",
        foreground="#6d6760",
        wraplength=560,
        justify="left",
    )
    info.pack(anchor="w", pady=(0, 14))

    status = ttk.Label(frame, text="就绪" if startup_enabled() else "尚未安装或未开启自启", foreground="#6d6760")
    status.pack(anchor="w", pady=(0, 10))

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x")
    install_btn = ttk.Button(buttons, text="安装并启动")
    install_btn.pack(side="right")
    ttk.Button(buttons, text="退出", command=root.destroy).pack(side="right", padx=(0, 8))
    ttk.Button(buttons, text="卸载", command=lambda: do_uninstall()).pack(side="left")

    def do_install() -> None:
        target = Path(path_var.get().strip() or default_target())
        install_btn.configure(state="disabled")
        status.configure(text="正在安装…")
        root.update_idletasks()
        ok, msg = install(target, autostart=auto_var.get(), launch=launch_var.get())
        status.configure(text=msg)
        install_btn.configure(state="normal")
        if ok:
            messagebox.showinfo(APP_NAME, msg + "\n\n访问地址：http://127.0.0.1:8791/")
        else:
            messagebox.showerror(APP_NAME, msg)

    def do_uninstall() -> None:
        target = Path(path_var.get().strip() or default_target())
        if not messagebox.askyesno(APP_NAME, "确定卸载 %s 吗？" % target):
            return
        ok, msg = uninstall(target)
        status.configure(text=msg)
        messagebox.showinfo(APP_NAME, msg) if ok else messagebox.showerror(APP_NAME, msg)

    install_btn.configure(command=do_install)
    root.mainloop()
    return 0


def main() -> int:
    if "--uninstall" in sys.argv:
        target = Path(_arg_value("--target") or default_target())
        ok, msg = uninstall(target)
        print(msg)
        return 0 if ok else 1
    if "--silent" in sys.argv:
        return run_silent()
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
