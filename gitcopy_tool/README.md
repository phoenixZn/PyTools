# GitCopy Tool

基于 Git 规则筛选文件并复制目录内容的小工具，包含命令行版和 GUI 版。

它不是简单的“整目录复制”，而是调用 `git ls-files` 获取应纳入复制的文件集合，因此会自动遵守 `.gitignore` / `.git/info/exclude` / 全局 ignore 规则。

## 功能概述

- 按 Git 规则筛选文件：包含已跟踪文件 + 未跟踪但未被忽略的文件。
- 支持冲突策略：`skip` / `overwrite` / `newer`。
- 支持并发复制（多线程）。
- 实时输出日志，便于 GUI 读取和展示。
- GUI 支持停止任务、清空显示区、保存日志到目标目录。
- GUI 支持 `.ini` 配置文件加载与保存（预设命令行参数）。

## 目录结构

- `gitcopy_cmd.py`：核心复制逻辑 + CLI 入口。
- `gitcopy_gui.py`：Tkinter 图形界面，负责收集参数和展示日志。
- `run_cmd.bat`：Windows 下启动命令行版本。
- `run_gui.bat`：Windows 下启动 GUI 版本。

## 运行环境

- Python 3.9+（建议）
- 已安装并可在命令行使用 `git`
- `source` 必须位于某个 Git 仓库内（可以是仓库根目录或子目录）

## 使用说明

### 1) 命令行版本

在 `gitcopy_tool` 目录执行：

```bash
python gitcopy_cmd.py --source "E:\repo\src" --target "E:\backup\src_copy"
```

可选参数：

- `--policy`：冲突策略，默认 `skip`
  - `skip`：目标文件已存在则跳过
  - `overwrite`：目标文件已存在则覆盖
  - `newer`：仅当源文件更新时间 **晚于** 目标文件时才复制，否则跳过
- `--workers`：并发线程数，默认 `4`，最小有效值为 `1`

示例：

```bash
python gitcopy_cmd.py ^
  --source "E:\work\myrepo\subdir" ^
  --target "D:\backup\subdir_copy" ^
  --policy newer ^
  --workers 8
```

### 2) Windows 快捷启动（命令行）

双击：

- `run_cmd.bat`

或在命令行中使用（可透传参数）：

```bat
run_cmd.bat --source "E:\repo\src" --target "E:\backup\src_copy" --policy skip --workers 4
```

### 3) GUI 版本

启动方式：

- 双击 `run_gui.bat`
- 或执行 `python gitcopy_gui.py`

操作步骤：

1. 选择“源目录”和“目标目录”。
2. 选择冲突策略（`skip` / `overwrite` / `newer`）。
3. 输入线程数（正整数）。
4. 点击“开始复制”。
5. 可在日志窗口实时查看进度；如需中断可点“停止任务”。
6. 任务结束后，可点击“保存log文件”将当前日志写入目标目录。
7. 可通过“加载配置/保存配置”读取或写入 `.ini` 参数预设。
8. 若目标目录已存在，点击“开始复制”时 GUI 会弹出确认提示。
9. 可点击“删除Target目录”清空目标目录（会二次确认）。

### 4) GUI 配置文件（`.ini`）

GUI 默认使用 `gui_config.ini`（与脚本同目录），配置段名为 `[gitcopy]`。

示例：

```ini
[gitcopy]
source = E:\work\myrepo
target = D:\backup\myrepo_copy
policy = skip
workers = 4
```

字段说明：

- `source`：源目录
- `target`：目标目录
- `policy`：冲突策略（`skip` / `overwrite` / `newer`）
- `workers`：线程数（正整数）

## 日志与退出码

### 日志内容（CLI）

命令行会输出：

- 源目录、目标目录、仓库根目录
- 冲突策略、线程数、待复制文件数、待复制大小
- `source` 目录下探测到的 `.gitignore` 列表（用于排查）
- 每个文件的处理结果（`[COPIED]` / `[SKIPPED]` / `[FAILED]`）、进度、速度、预计剩余时间
- 最终汇总统计

### 退出码（CLI）

- `0`：整体成功（即使有跳过，只要无失败）
- `1`：参数错误、找不到仓库、`git` 调用失败等启动/流程异常
- `2`：流程执行完成，但存在失败文件

GUI 会在日志中显示子进程退出码（`[GUI] 任务结束，退出码: X`）。

## 真实行为说明（与实现保持一致）

- 复制文件集合来源于：
  - `git ls-files --cached --others --exclude-standard`
- 这意味着：
  - 会复制：已跟踪文件、未跟踪但未忽略文件
  - 不会复制：被 Git ignore 规则排除的文件
- 若 `source` 不是仓库根目录，而是其子目录，会只复制该子目录下符合规则的文件。
- 文件复制使用 `shutil.copy2`，会尽可能保留元数据（如修改时间）。
- `--workers` 小于等于 0 时，CLI 实际会强制为至少 1（GUI 已先做正整数校验）。

## 代码实现思路概要

### 1) CLI 核心流程（`gitcopy_cmd.py`）

1. 参数解析和输入校验：
   - 检查 `policy` 合法性。
   - 检查 `source` 是否存在且为目录。
   - 创建 `target` 目录（不存在则自动创建）。
2. 定位仓库根目录：
   - 调用 `git -C <source> rev-parse --show-toplevel`。
3. 扫描复制任务：
   - 在仓库根执行 `git ls-files --cached --others --exclude-standard`。
   - 过滤出位于 `source` 下的文件，构建任务清单（源路径、目标路径、相对路径、大小）。
4. 并发复制：
   - `workers=1` 时串行复制；
   - 否则通过 `ThreadPoolExecutor` 并发复制。
5. 冲突处理与结果记录：
   - 在单文件复制阶段按 `policy` 决策跳过/覆盖/比较新旧。
   - 记录 copied/skipped/failed 数量、速度、ETA，并实时打印日志。
6. 汇总与退出：
   - 打印总览统计和失败列表；
   - 根据失败数返回退出码（0/2），异常时返回 1。

### 2) GUI 架构（`gitcopy_gui.py`）

- GUI 本身不做复制逻辑，只负责：
  - 参数输入与基础校验；
  - 启动 `gitcopy_cmd.py` 子进程；
  - 读取并展示子进程 stdout。
- 为避免 Windows 中文乱码：
  - 启动时使用 `python -u -X utf8`；
  - 并设置 `PYTHONUTF8=1` 与 `PYTHONIOENCODING=utf-8`。
- 通过后台线程读子进程输出，主线程周期性从队列取日志并刷新文本框，避免界面卡死。

## 常见问题

### Q1：提示“无法定位 Git 仓库”

原因：`source` 不在 Git 仓库内，或本机 `git` 不可用。  
处理：确认目录在仓库中，且命令行可执行 `git --version`。

### Q2：为什么有些文件没被复制？

原因：这些文件可能被 `.gitignore` / `exclude` / 全局 ignore 命中。  
处理：检查 Git ignore 规则，或用 `git check-ignore -v <file>` 排查。

### Q3：`newer` 策略具体如何判断？

按文件修改时间（mtime）比较：仅当源文件 mtime 大于目标文件 mtime 才复制；否则跳过。
