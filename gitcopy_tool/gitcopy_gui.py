#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gitcopy_gui.py

使用说明（简短）：
1) 双击 run_gui.bat 或执行：python gitcopy_gui.py
2) 选择 source/target，设置策略和线程数，点击“开始复制”
3) 日志区会实时显示 cmd 输出；可清理日志、保存日志到 target 目录
"""

from __future__ import annotations

import configparser
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


class GitCopyGuiApp:
    """GitCopy GUI 主应用，仅负责参数收集和日志可视化。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("GitCopy Tool")
        self.root.geometry("980x700")

        self.current_process: subprocess.Popen[str] | None = None
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.base_dir = Path(__file__).resolve().parent
        self.cmd_script = self.base_dir / "gitcopy_cmd.py"
        self.default_config_path = self.base_dir / "gui_config.ini"

        self.source_var = tk.StringVar()
        self.target_var = tk.StringVar()
        self.policy_var = tk.StringVar(value="skip")
        self.workers_var = tk.StringVar(value="4")
        self.config_path_var = tk.StringVar(value=str(self.default_config_path))
        self.status_var = tk.StringVar(value="就绪")

        self._build_ui()
        self._load_config(silent=True)
        self._poll_log_queue()

    def _build_ui(self) -> None:
        frame = ttk.Frame(self.root, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text="源目录").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(frame, textvariable=self.source_var, width=90).grid(row=0, column=1, sticky="we", pady=4)
        ttk.Button(frame, text="浏览...", command=self._pick_source).grid(row=0, column=2, padx=8, pady=4)

        ttk.Label(frame, text="目标目录").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(frame, textvariable=self.target_var, width=90).grid(row=1, column=1, sticky="we", pady=4)
        ttk.Button(frame, text="浏览...", command=self._pick_target).grid(row=1, column=2, padx=8, pady=4)

        ttk.Label(frame, text="冲突策略").grid(row=2, column=0, sticky="w", pady=4)
        policy_combo = ttk.Combobox(
            frame,
            textvariable=self.policy_var,
            values=["skip", "overwrite", "newer"],
            state="readonly",
            width=16,
        )
        policy_combo.grid(row=2, column=1, sticky="w", pady=4)

        ttk.Label(frame, text="线程数").grid(row=2, column=1, sticky="e", padx=(0, 140), pady=4)
        ttk.Entry(frame, textvariable=self.workers_var, width=8).grid(row=2, column=1, sticky="e", pady=4)

        ttk.Label(frame, text="配置文件(.ini)").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(frame, textvariable=self.config_path_var, width=90).grid(row=3, column=1, sticky="we", pady=4)
        ttk.Button(frame, text="浏览...", command=self._pick_config).grid(row=3, column=2, padx=8, pady=4)

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=4, column=0, columnspan=3, sticky="we", pady=(8, 10))

        self.start_btn = ttk.Button(btn_frame, text="开始复制", command=self._start_copy)
        self.start_btn.pack(side=tk.LEFT, padx=4)

        ttk.Button(btn_frame, text="复制命令行", command=self._copy_command_line).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="加载配置", command=self._load_config).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="保存配置", command=self._save_config).pack(side=tk.LEFT, padx=4)

        self.stop_btn = ttk.Button(btn_frame, text="停止任务", command=self._stop_copy, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="删除Target目录", command=self._delete_target_dir).pack(side=tk.LEFT, padx=4)

        ttk.Button(btn_frame, text="清理Log显示区", command=self._clear_log).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_frame, text="保存log文件", command=self._save_log).pack(side=tk.LEFT, padx=4)

        ttk.Label(btn_frame, textvariable=self.status_var).pack(side=tk.RIGHT, padx=4)

        self.log_text = tk.Text(frame, wrap=tk.NONE, height=30)
        self.log_text.grid(row=5, column=0, columnspan=3, sticky="nsew")

        y_scroll = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=self.log_text.yview)
        y_scroll.grid(row=5, column=3, sticky="ns")
        self.log_text.configure(yscrollcommand=y_scroll.set)

        x_scroll = ttk.Scrollbar(frame, orient=tk.HORIZONTAL, command=self.log_text.xview)
        x_scroll.grid(row=6, column=0, columnspan=3, sticky="we")
        self.log_text.configure(xscrollcommand=x_scroll.set)

        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(5, weight=1)

    def _pick_source(self) -> None:
        path = filedialog.askdirectory(title="选择源目录")
        if path:
            self.source_var.set(path)

    def _pick_target(self) -> None:
        path = filedialog.askdirectory(title="选择目标目录")
        if path:
            self.target_var.set(path)

    def _pick_config(self) -> None:
        path = filedialog.asksaveasfilename(
            title="选择配置文件",
            defaultextension=".ini",
            filetypes=[("INI 配置文件", "*.ini"), ("所有文件", "*.*")],
            initialfile=Path(self.config_path_var.get().strip() or "gui_config.ini").name,
        )
        if path:
            self.config_path_var.set(path)

    def _load_config(self, silent: bool = False) -> None:
        config_path = Path(self.config_path_var.get().strip() or self.default_config_path)
        self.config_path_var.set(str(config_path))
        if not config_path.exists():
            if not silent:
                messagebox.showwarning("读取配置", f"配置文件不存在：{config_path}")
            return

        parser = configparser.ConfigParser()
        try:
            parser.read(config_path, encoding="utf-8")
            section = parser["gitcopy"]
        except KeyError:
            messagebox.showerror("读取配置失败", "缺少 [gitcopy] 配置段。")
            return
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("读取配置失败", str(exc))
            return

        source = section.get("source", "").strip()
        target = section.get("target", "").strip()
        policy = section.get("policy", "skip").strip()
        workers = section.get("workers", "4").strip()

        if source:
            self.source_var.set(source)
        if target:
            self.target_var.set(target)
        if policy in {"skip", "overwrite", "newer"}:
            self.policy_var.set(policy)
        if workers.isdigit() and int(workers) > 0:
            self.workers_var.set(workers)

        self.status_var.set("配置已加载")
        self._append_log(f"[GUI] 已加载配置文件: {config_path}")

    def _save_config(self) -> None:
        config_path = Path(self.config_path_var.get().strip() or self.default_config_path)
        self.config_path_var.set(str(config_path))
        config_path.parent.mkdir(parents=True, exist_ok=True)

        parser = configparser.ConfigParser()
        parser["gitcopy"] = {
            "source": self.source_var.get().strip(),
            "target": self.target_var.get().strip(),
            "policy": self.policy_var.get().strip(),
            "workers": self.workers_var.get().strip(),
        }
        try:
            with config_path.open("w", encoding="utf-8") as f:
                parser.write(f)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("保存配置失败", str(exc))
            return

        self.status_var.set("配置已保存")
        self._append_log(f"[GUI] 已保存配置文件: {config_path}")
        messagebox.showinfo("保存成功", f"配置已保存到：{config_path}")

    def _start_copy(self) -> None:
        cmd = self._build_cmd()
        if cmd is None:
            return
        target = self.target_var.get().strip()
        target_path = Path(target)
        if target_path.exists():
            confirmed = messagebox.askyesno(
                "目标目录已存在",
                f"目标目录已存在：\n{target_path}\n\n是否继续复制？",
            )
            if not confirmed:
                self.status_var.set("已取消")
                self._append_log(f"[GUI] 用户取消复制，目标目录已存在: {target_path}")
                return
        if not self.cmd_script.exists():
            messagebox.showerror("脚本不存在", f"未找到核心脚本：{self.cmd_script}")
            return
        if self.current_process and self.current_process.poll() is None:
            messagebox.showwarning("任务运行中", "当前已有任务在运行，请先停止。")
            return

        cmd_display = self._quote_cmd(cmd)

        self._append_log("=" * 72)
        self._append_log(f"[CMD] {cmd_display}")
        self._append_log("=" * 72)

        self.status_var.set("运行中")
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)

        try:
            child_env = os.environ.copy()
            # 强制子进程以 UTF-8 输出，避免 Windows 默认代码页导致的中文乱码。
            child_env["PYTHONUTF8"] = "1"
            child_env["PYTHONIOENCODING"] = "utf-8"
            self.current_process = subprocess.Popen(
                cmd,
                cwd=str(self.base_dir),
                env=child_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except Exception as exc:  # noqa: BLE001
            self.status_var.set("启动失败")
            self.start_btn.configure(state=tk.NORMAL)
            self.stop_btn.configure(state=tk.DISABLED)
            messagebox.showerror("启动失败", str(exc))
            return

        threading.Thread(target=self._read_process_output, daemon=True).start()

    def _copy_command_line(self) -> None:
        cmd = self._build_cmd()
        if cmd is None:
            return
        cmd_display = self._quote_cmd(cmd)
        self.root.clipboard_clear()
        self.root.clipboard_append(cmd_display)
        self.status_var.set("命令行已复制")
        self._append_log(f"[GUI] 已复制命令行到剪贴板: {cmd_display}")

    def _build_cmd(self) -> list[str] | None:
        source = self.source_var.get().strip()
        target = self.target_var.get().strip()
        policy = self.policy_var.get().strip()
        workers = self.workers_var.get().strip()

        if not source or not target:
            messagebox.showerror("参数错误", "请先选择源目录和目标目录。")
            return None
        if policy not in {"skip", "overwrite", "newer"}:
            messagebox.showerror("参数错误", "冲突策略必须是 skip / overwrite / newer。")
            return None
        if not workers.isdigit() or int(workers) <= 0:
            messagebox.showerror("参数错误", "线程数必须是大于0的整数。")
            return None

        return [
            sys.executable,
            "-u",
            "-X",
            "utf8",
            str(self.cmd_script),
            "--source",
            source,
            "--target",
            target,
            "--policy",
            policy,
            "--workers",
            workers,
        ]

    def _stop_copy(self) -> None:
        if self.current_process and self.current_process.poll() is None:
            self.current_process.terminate()
            self._append_log("[GUI] 已请求停止任务。")

    def _delete_target_dir(self) -> None:
        target = self.target_var.get().strip()
        if not target:
            messagebox.showerror("删除失败", "请先设置目标目录。")
            return

        target_path = Path(target)
        if not target_path.exists():
            messagebox.showinfo("无需删除", f"目标目录不存在：{target_path}")
            return
        if not target_path.is_dir():
            messagebox.showerror("删除失败", f"目标路径不是目录：{target_path}")
            return

        confirmed = messagebox.askyesno(
            "确认删除",
            f"将删除整个目标目录及其所有内容：\n{target_path}\n\n此操作不可撤销，是否继续？",
        )
        if not confirmed:
            self.status_var.set("已取消删除")
            self._append_log(f"[GUI] 用户取消删除目标目录: {target_path}")
            return

        try:
            shutil.rmtree(target_path)
            self.status_var.set("目标目录已删除")
            self._append_log(f"[GUI] 已删除目标目录: {target_path}")
            messagebox.showinfo("删除成功", f"已删除目标目录：{target_path}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("删除失败", str(exc))

    def _read_process_output(self) -> None:
        assert self.current_process is not None

        proc = self.current_process
        if proc.stdout is not None:
            for line in proc.stdout:
                self.log_queue.put(line.rstrip("\n"))

        return_code = proc.wait()
        self.log_queue.put(f"[GUI] 任务结束，退出码: {return_code}")
        self.log_queue.put("__PROCESS_DONE__")

    def _poll_log_queue(self) -> None:
        try:
            while True:
                line = self.log_queue.get_nowait()
                if line == "__PROCESS_DONE__":
                    self.status_var.set("已完成")
                    self.start_btn.configure(state=tk.NORMAL)
                    self.stop_btn.configure(state=tk.DISABLED)
                    self.current_process = None
                    continue
                self._append_log(line)
        except queue.Empty:
            pass
        finally:
            self.root.after(100, self._poll_log_queue)

    def _clear_log(self) -> None:
        self.log_text.delete("1.0", tk.END)

    def _save_log(self) -> None:
        target = self.target_var.get().strip()
        if not target:
            messagebox.showerror("保存失败", "请先设置目标目录。")
            return

        target_path = Path(target)
        try:
            target_path.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d_%H%M%S")
            file_path = target_path / f"gitcopy_{ts}.log"
            content = self.log_text.get("1.0", tk.END)
            file_path.write_text(content, encoding="utf-8")
            messagebox.showinfo("保存成功", f"日志已保存到：{file_path}")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("保存失败", str(exc))

    def _append_log(self, line: str) -> None:
        self.log_text.insert(tk.END, line + "\n")
        self.log_text.see(tk.END)

    @staticmethod
    def _quote_cmd(cmd: list[str]) -> str:
        quoted = []
        for part in cmd:
            if " " in part or "\t" in part:
                quoted.append(f'"{part}"')
            else:
                quoted.append(part)
        return " ".join(quoted)


def main() -> None:
    root = tk.Tk()
    app = GitCopyGuiApp(root)
    if os.name == "nt":
        try:
            root.iconbitmap(default="")
        except Exception:
            pass
    root.mainloop()


if __name__ == "__main__":
    main()
