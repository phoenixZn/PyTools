#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gitcopy_cmd.py

使用说明（简短）：
1) 在命令行执行：
   python gitcopy_cmd.py --source "E:\\repo\\src" --target "E:\\backup\\src_copy"
2) 可选参数：
   --policy skip|overwrite|newer   冲突策略（默认 skip）
   --workers N                     并发复制线程数（默认 4）
3) 日志会实时输出到 stdout，可供 GUI 子进程实时读取。
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Optional, Set


COPY_POLICIES = ("skip", "overwrite", "newer")


def configure_stdio() -> None:
    """
    统一 stdout/stderr 编码与刷新行为。
    在 Windows 管道场景下可避免中文乱码，并保证日志及时输出。
    """
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace", line_buffering=True)


@dataclass
class CopyTask:
    """单个文件复制任务。"""

    src: Path
    dst: Path
    relative_path: str
    size: int


@dataclass
class CopyResult:
    """单个文件复制结果。"""

    task: CopyTask
    status: str  # copied | skipped | failed
    message: str
    copied_bytes: int = 0


class GitCopyEngine:
    """基于 Git 规则筛选文件并复制到目标目录。"""

    def __init__(
        self,
        source: Path,
        target: Path,
        policy: str = "skip",
        workers: int = 4,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.source = source.resolve()
        self.target = target.resolve()
        self.policy = policy
        self.workers = max(1, workers)
        self.logger = logger or self._default_logger

        self.repo_root: Optional[Path] = None
        self.failures: List[CopyResult] = []
        self.total_files = 0
        self.total_bytes = 0
        self.copied_files = 0
        self.skipped_files = 0
        self.failed_files = 0
        self.copied_bytes = 0

        self._lock = threading.Lock()
        self._start_ts = 0.0

    def _default_logger(self, message: str) -> None:
        print(message, flush=True)

    def log(self, message: str) -> None:
        self.logger(message)

    def run(self) -> int:
        """执行完整复制流程，返回进程退出码。"""
        self._validate_inputs()
        self.repo_root = self._detect_repo_root()
        effective_gitignores = self._collect_gitignore_files()
        tasks = self._scan_copy_tasks()

        self.total_files = len(tasks)
        self.total_bytes = sum(t.size for t in tasks)

        self.log("=" * 72)
        self.log(f"源目录: {self.source}")
        self.log(f"目标目录: {self.target}")
        self.log(f"Git仓库根目录: {self.repo_root}")
        self.log(f"冲突策略: {self.policy}")
        self.log(f"并发线程: {self.workers}")
        self.log(f"待复制文件数: {self.total_files}")
        self.log(f"待复制总大小: {self._format_size(self.total_bytes)}")
        self.log("-" * 72)
        self.log("源目录中检测到的 .gitignore 文件：")
        if effective_gitignores:
            for p in effective_gitignores:
                self.log(f"  - {p}")
        else:
            self.log("  (未找到 .gitignore 文件)")
        self.log("=" * 72)

        if not tasks:
            self.log("没有可复制的文件（Git规则筛选后为空）。")
            return 0

        self._start_ts = time.time()
        self._copy_tasks(tasks)
        return self._print_summary()

    def _validate_inputs(self) -> None:
        if self.policy not in COPY_POLICIES:
            raise ValueError(f"不支持的策略: {self.policy}")
        if not self.source.exists() or not self.source.is_dir():
            raise FileNotFoundError(f"源目录不存在或不是目录: {self.source}")
        self.target.mkdir(parents=True, exist_ok=True)

    def _detect_repo_root(self) -> Path:
        """检测 source 所在 Git 仓库根目录。"""
        cmd = [
            "git",
            "-C",
            str(self.source),
            "rev-parse",
            "--show-toplevel",
        ]
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            err = result.stderr.strip() or "未知错误"
            raise RuntimeError(
                "无法定位 Git 仓库。请确认 source 位于一个 Git 仓库内，且 git 已安装。\n"
                f"git 错误: {err}"
            )
        return Path(result.stdout.strip()).resolve()

    def _collect_gitignore_files(self) -> List[str]:
        """列出 source 内所有 .gitignore 文件（用于可视化和排查规则来源）。"""
        gitignore_files: List[str] = []
        for root, _, files in os.walk(self.source):
            if ".git" in Path(root).parts:
                continue
            if ".gitignore" in files:
                path = Path(root) / ".gitignore"
                gitignore_files.append(str(path.relative_to(self.source)).replace("\\", "/"))
        return sorted(gitignore_files)

    def _scan_copy_tasks(self) -> List[CopyTask]:
        """使用 git ls-files 以 Git 标准规则筛选可复制文件。"""
        assert self.repo_root is not None
        source_rel = os.path.relpath(self.source, self.repo_root).replace("\\", "/")
        if source_rel == ".":
            source_rel = ""

        cmd = [
            "git",
            "-C",
            str(self.repo_root),
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
        ]
        if source_rel:
            cmd.extend(["--", source_rel])

        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
        if result.returncode != 0:
            err = result.stderr.decode("utf-8", errors="replace").strip() or "未知错误"
            raise RuntimeError(f"执行 git ls-files 失败: {err}")

        items = [x for x in result.stdout.split(b"\x00") if x]
        tasks: List[CopyTask] = []
        seen: Set[str] = set()
        for raw in items:
            rel_repo = raw.decode("utf-8", errors="replace").replace("\\", "/")
            abs_file = (self.repo_root / rel_repo).resolve()
            if not abs_file.is_file():
                continue
            try:
                rel_to_source = abs_file.relative_to(self.source)
            except ValueError:
                continue

            rel_norm = str(rel_to_source).replace("\\", "/")
            if rel_norm in seen:
                continue
            seen.add(rel_norm)

            dst_file = self.target / rel_to_source
            size = abs_file.stat().st_size
            tasks.append(
                CopyTask(
                    src=abs_file,
                    dst=dst_file,
                    relative_path=rel_norm,
                    size=size,
                )
            )
        tasks.sort(key=lambda x: x.relative_path)
        return tasks

    def _copy_tasks(self, tasks: Iterable[CopyTask]) -> None:
        if self.workers == 1:
            for task in tasks:
                result = self._copy_one(task)
                self._record_result(result)
            return

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as executor:
            futures = [executor.submit(self._copy_one, task) for task in tasks]
            for future in concurrent.futures.as_completed(futures):
                result = future.result()
                self._record_result(result)

    def _copy_one(self, task: CopyTask) -> CopyResult:
        try:
            task.dst.parent.mkdir(parents=True, exist_ok=True)
            if task.dst.exists():
                if self.policy == "skip":
                    return CopyResult(task=task, status="skipped", message="目标已存在，已跳过")
                if self.policy == "newer":
                    src_mtime = task.src.stat().st_mtime
                    dst_mtime = task.dst.stat().st_mtime
                    if src_mtime <= dst_mtime:
                        return CopyResult(task=task, status="skipped", message="目标较新或同新，已跳过")

            shutil.copy2(task.src, task.dst)
            return CopyResult(
                task=task,
                status="copied",
                message="复制成功",
                copied_bytes=task.size,
            )
        except Exception as exc:  # noqa: BLE001 - 需要吞并单文件异常，继续整体流程
            return CopyResult(task=task, status="failed", message=f"{type(exc).__name__}: {exc}")

    def _record_result(self, result: CopyResult) -> None:
        with self._lock:
            if result.status == "copied":
                self.copied_files += 1
                self.copied_bytes += result.copied_bytes
                prefix = "[COPIED]"
            elif result.status == "skipped":
                self.skipped_files += 1
                prefix = "[SKIPPED]"
            else:
                self.failed_files += 1
                self.failures.append(result)
                prefix = "[FAILED]"

            elapsed = max(time.time() - self._start_ts, 1e-6)
            speed = self.copied_bytes / elapsed
            remaining_bytes = max(self.total_bytes - self.copied_bytes, 0)
            eta = remaining_bytes / speed if speed > 1 else -1

            self.log(
                f"[{self.copied_files + self.skipped_files + self.failed_files}/{self.total_files}] "
                f"{prefix} {result.task.relative_path}  ---- {result.message}，"
                f"速度: {self._format_size(speed)}/s"
            )

    def _print_summary(self) -> int:
        elapsed = max(time.time() - self._start_ts, 1e-6)
        self.log("=" * 72)
        self.log("复制完成")
        self.log(f"总文件数: {self.total_files}")
        self.log(f"成功复制: {self.copied_files}")
        self.log(f"跳过文件: {self.skipped_files}")
        self.log(f"失败文件: {self.failed_files}")
        self.log(f"累计复制: {self._format_size(self.copied_bytes)}")
        self.log(f"总耗时: {elapsed:.2f}s")
        self.log(f"平均速度: {self._format_size(self.copied_bytes / elapsed)}/s")

        if self.failures:
            self.log("-" * 72)
            self.log("失败项列表：")
            for fail in self.failures:
                self.log(f"  - {fail.task.relative_path}: {fail.message}")
            self.log("=" * 72)
            return 2

        self.log("=" * 72)
        return 0

    @staticmethod
    def _format_size(num_bytes: float) -> str:
        units = ["B", "KB", "MB", "GB", "TB"]
        size = float(num_bytes)
        for unit in units:
            if size < 1024 or unit == units[-1]:
                return f"{size:.2f}{unit}"
            size /= 1024
        return f"{size:.2f}TB"

    @staticmethod
    def _format_eta(seconds: float) -> str:
        if seconds < 0:
            return "--"
        seconds = int(seconds)
        h = seconds // 3600
        m = (seconds % 3600) // 60
        s = seconds % 60
        if h > 0:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="按 Git 规则复制目录（基于 git ls-files）。")
    parser.add_argument("--source", required=True, help="源目录路径（必须位于 Git 仓库内）")
    parser.add_argument("--target", required=True, help="目标目录路径")
    parser.add_argument(
        "--policy",
        default="skip",
        choices=COPY_POLICIES,
        help="冲突策略：skip(跳过)/overwrite(覆盖)/newer(保留较新)",
    )
    parser.add_argument("--workers", type=int, default=4, help="复制线程数（默认 4）")
    return parser


def main() -> int:
    configure_stdio()
    parser = build_parser()
    args = parser.parse_args()

    try:
        engine = GitCopyEngine(
            source=Path(args.source),
            target=Path(args.target),
            policy=args.policy,
            workers=args.workers,
        )
        return engine.run()
    except Exception as exc:  # noqa: BLE001 - 命令行主入口统一兜底
        print(f"[ERROR] {type(exc).__name__}: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
