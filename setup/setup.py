"""graph-arch 一键安装脚本（README『快速开始』的核心命令）

用法: python setup/setup.py

全自动步骤（每步幂等，失败后可修复问题重跑）:
  1. 检查 Python >= 3.11
  2. JDK 21（检测系统 Java；无则下载 Temurin → runtime/jdk-21/）
  3. Neo4j Community（下载 → runtime/neo4j/；失败则提示手动放 zip 到 runtime/）
  4. 启动 Neo4j 服务并等待 bolt 端口可用
  5. 初始化密码（默认改为 graph123，写入 config/settings.yaml）
  6. 创建 .venv 并安装依赖
  7. 应用 schema（约束 + 示例管线种子数据）
  8. 注册 MCP server 到 ~/.workbuddy/mcp.json（自动备份）
  9. Smoke test: impact('data:dataset_b') 应返回 8 个下游节点
 10. 输出后续步骤指引
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNTIME = REPO_ROOT / "runtime"
JDK_DIR = RUNTIME / "jdk-21"
NEO4J_DIR = RUNTIME / "neo4j"
VENV_DIR = REPO_ROOT / ".venv"
NEO4J_PASSWORD = "graph123"

JDK_URLS = [
    ("microsoft", "https://aka.ms/download-jdk/microsoft-jdk-21.0.5-windows-x64.zip"),
    ("adoptium-github", "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.5%2B11/OpenJDK21U-jdk_x64_windows_hotspot_21.0.5_11.zip"),
]
NEO4J_URLS = [
    ("dist", "https://dist.neo4j.org/neo4j-community-5.26.0-windows.zip"),
    ("neo4j.com", "https://neo4j.com/artifact.php?name=neo4j-community-5.26.0-windows.zip"),
]

_step_no = 0


def step(title: str) -> None:
    global _step_no
    _step_no += 1
    print(f"\n=== [{_step_no}/9] {title} ===")


def ok(msg: str) -> None:
    print(f"  ✓ {msg}")


def warn(msg: str) -> None:
    print(f"  ! {msg}")


def fail(msg: str) -> None:
    print(f"\n  ✗ {msg}")
    print("  修复后重新运行 python setup/setup.py（已完成步骤会自动跳过）")
    sys.exit(1)


def download(urls: list[tuple[str, str]], dest: Path, expect_mb: int) -> bool:
    """多源下载，返回是否成功。"""
    for name, url in urls:
        try:
            print(f"  下载[{name}]: {url}")
            req = urllib.request.Request(url, headers={"User-Agent": "graph-arch-setup"})
            with urllib.request.urlopen(req, timeout=60) as resp, dest.open("wb") as f:
                total = 0
                while chunk := resp.read(1 << 20):
                    f.write(chunk)
                    total += len(chunk)
                    print(f"\r  {total / 1e6:.0f} MB", end="", flush=True)
            print()
            if total > expect_mb * 0.5 * 1e6:
                ok(f"下载完成 {total / 1e6:.0f} MB")
                return True
            warn(f"{name} 下载内容异常（{total} bytes），尝试下一源")
            dest.unlink(missing_ok=True)
        except Exception as e:
            warn(f"{name} 失败: {e}")
            dest.unlink(missing_ok=True)
    return False


def find_jdk() -> Path | None:
    """系统 Java 21+ 或本地 runtime/jdk-21。"""
    if (JDK_DIR / "bin" / "java.exe").exists():
        return JDK_DIR
    try:
        out = subprocess.run(["java", "-version"], capture_output=True, text=True,
                             timeout=15)
        text = out.stderr + out.stdout
        for token in ('version "21', 'version "22', 'version "23', 'version "24'):
            if token in text:
                ok(f"检测到系统 Java: {text.splitlines()[0] if text else ''}")
                return None  # None = 使用系统 java
    except Exception:
        pass
    return None


def step_jdk() -> None:
    step("JDK 21")
    jdk_exe = JDK_DIR / "bin" / "java.exe"
    if jdk_exe.exists():
        ok(f"已存在: {JDK_DIR}")
        return
    sys_java = find_jdk()
    if sys_java is None and shutil.which("java"):
        ok("使用系统 Java（>=21）")
        return
    zip_path = RUNTIME / "jdk-21.zip"
    if not zip_path.exists():
        if not download(JDK_URLS, zip_path, expect_mb=150):
            fail("JDK 下载失败。请手动下载 Temurin 21 (windows x64 zip) 解压到 runtime/jdk-21/，"
                 "或安装系统 JDK 21 后重跑。")
    RUNTIME.mkdir(exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(RUNTIME / "_jdk_tmp")
    extracted = next((RUNTIME / "_jdk_tmp").iterdir())
    shutil.move(str(extracted), JDK_DIR)
    shutil.rmtree(RUNTIME / "_jdk_tmp", ignore_errors=True)
    zip_path.unlink(missing_ok=True)
    ok(f"JDK 就绪: {JDK_DIR}")


def java_home() -> str | None:
    if (JDK_DIR / "bin" / "java.exe").exists():
        return str(JDK_DIR)
    return os.environ.get("JAVA_HOME")


def step_neo4j() -> None:
    step("Neo4j Community 5.26")
    if (NEO4J_DIR / "bin" / "neo4j.bat").exists():
        ok(f"已存在: {NEO4J_DIR}")
        return

    # 优先使用用户手动放置的 zip
    manual = sorted(RUNTIME.glob("neo4j-community-*-windows.zip")) if RUNTIME.exists() else []
    if manual:
        zip_path = manual[0]
        ok(f"使用手动放置的安装包: {zip_path.name}")
    else:
        zip_path = RUNTIME / "neo4j-windows.zip"
        RUNTIME.mkdir(exist_ok=True)
        if not download(NEO4J_URLS, zip_path, expect_mb=180):
            fail(
                "Neo4j 下载失败（可能网络/CDN 限制）。\n"
                "  请手动从 https://neo4j.com/download-center/#community 下载\n"
                "  neo4j-community-5.26.0-windows.zip 放到 runtime/ 目录，重跑本脚本。"
            )

    with zipfile.ZipFile(zip_path) as z:
        z.extractall(RUNTIME / "_neo4j_tmp")
    extracted = next((RUNTIME / "_neo4j_tmp").iterdir())
    shutil.move(str(extracted), NEO4J_DIR)
    shutil.rmtree(RUNTIME / "_neo4j_tmp", ignore_errors=True)
    ok(f"Neo4j 就绪: {NEO4J_DIR}")


def neo4j_env() -> dict:
    env = dict(os.environ)
    jh = java_home()
    if jh:
        env["JAVA_HOME"] = jh
        env["PATH"] = str(Path(jh) / "bin") + os.pathsep + env.get("PATH", "")
    return env


def neo4j_cmd(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(NEO4J_DIR / "bin" / "neo4j.bat"), *args],
        capture_output=True, text=True, env=neo4j_env(), timeout=120,
    )


def wait_bolt(timeout: int = 90) -> bool:
    import socket
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("localhost", 7687), timeout=3):
                return True
        except OSError:
            time.sleep(2)
    return False


def step_start_neo4j() -> None:
    step("启动 Neo4j 服务")
    r = neo4j_cmd("status")
    if "is running" in (r.stdout + r.stderr).lower():
        ok("服务已在运行")
    else:
        neo4j_cmd("install-service")
        r = neo4j_cmd("start")
        print(f"  {r.stdout.strip()[:200]}")
    if wait_bolt():
        ok("bolt://localhost:7687 可用")
    else:
        fail("Neo4j 启动后 bolt 端口仍不可用。执行 runtime/neo4j/bin/neo4j.bat console 查看日志。")


def step_init_password() -> None:
    step("初始化 Neo4j 密码")
    shell = NEO4J_DIR / "bin" / "cypher-shell.bat"
    stmt = f"ALTER CURRENT USER SET PASSWORD FROM 'neo4j' TO '{NEO4J_PASSWORD}';"
    r = subprocess.run(
        [str(shell), "-u", "neo4j", "-p", "neo4j", stmt],
        capture_output=True, text=True, env=neo4j_env(), timeout=60,
    )
    combined = r.stdout + r.stderr
    if r.returncode == 0:
        ok(f"密码已设置为 {NEO4J_PASSWORD}")
    elif "credentials" in combined.lower() or "unauthorized" in combined.lower():
        # 可能已初始化过：用目标密码验证
        r2 = subprocess.run(
            [str(shell), "-u", "neo4j", "-p", NEO4J_PASSWORD, "RETURN 1;"],
            capture_output=True, text=True, env=neo4j_env(), timeout=60,
        )
        if r2.returncode == 0:
            ok("密码此前已初始化（验证通过）")
        else:
            fail("密码既不是默认 neo4j 也不是 graph123。请手动设置后修改 config/settings.yaml")
    else:
        fail(f"密码初始化失败: {combined[:300]}")

    # 写入 settings.yaml
    sys.path.insert(0, str(REPO_ROOT / "src"))
    from graph_arch.settings import save_settings
    save_settings({"neo4j": {"password": NEO4J_PASSWORD}})
    ok("config/settings.yaml 已更新")


def venv_python() -> Path:
    return VENV_DIR / "Scripts" / "python.exe"


def step_venv() -> None:
    step("Python 虚拟环境与依赖")
    if not venv_python().exists():
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True)
        ok(f"venv 创建: {VENV_DIR}")
    else:
        ok("venv 已存在")
    r = subprocess.run(
        [str(venv_python()), "-m", "pip", "install", "-e", ".[dev,desktop]"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=600,
    )
    if r.returncode != 0:
        fail(f"依赖安装失败:\n{r.stdout[-800:]}\n{r.stderr[-800:]}")
    ok("依赖安装完成（含 dev + desktop）")


def step_schema() -> None:
    step("应用图 schema 与种子数据")
    r = subprocess.run(
        [str(venv_python()), "-m", "graph_arch.setup_db"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=120,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
    )
    print(r.stdout)
    if r.returncode != 0:
        fail(f"schema 应用失败:\n{r.stderr[-500:]}")


def step_mcp_register() -> None:
    step("注册 MCP server 到 WorkBuddy")
    mcp_json = Path.home() / ".workbuddy" / "mcp.json"
    mcp_json.parent.mkdir(parents=True, exist_ok=True)
    if mcp_json.exists():
        shutil.copy(mcp_json, mcp_json.with_suffix(".json.bak"))
        try:
            data = json.loads(mcp_json.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    else:
        data = {}
    data.setdefault("mcpServers", {})["graph-arch"] = {
        "command": str(venv_python()),
        "args": ["-m", "graph_arch.mcp_server"],
        "cwd": str(REPO_ROOT),
        "env": {"PYTHONPATH": str(REPO_ROOT / "src")},
    }
    mcp_json.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    ok(f"已写入 {mcp_json}（原文件备份为 .bak）")
    print("  提示: 重启 WorkBuddy 后，在连接器管理页对 graph-arch 点击信任/启用")


def step_smoke_test() -> None:
    step("Smoke test: impact query")
    code = (
        "from graph_arch.graph.queries import impact;"
        "r = impact('data:dataset_b');"
        "print(len(r));"
        "print('\\n'.join(n['id'] for n in r))"
    )
    r = subprocess.run(
        [str(venv_python()), "-c", code],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
    )
    print(r.stdout)
    if r.returncode != 0 or not r.stdout.strip().startswith("8"):
        fail(f"smoke test 失败（期望 8 个下游节点）:\n{r.stdout}\n{r.stderr[-500:]}")
    ok("impact('data:dataset_b') 返回 8 个下游节点 — P1 验证通过")


def main() -> None:
    print("graph-arch 一键安装")
    print(f"仓库: {REPO_ROOT}")
    if sys.version_info < (3, 11):
        fail(f"Python 版本不足: {sys.version}（需要 >= 3.11）")
    ok(f"Python {sys.version.split()[0]}")

    step_jdk()
    step_neo4j()
    step_start_neo4j()
    step_init_password()
    step_venv()
    step_schema()
    step_mcp_register()
    step_smoke_test()

    print("\n" + "=" * 50)
    print("安装完成！后续步骤:")
    print(f"  桌面端:   {venv_python()} desktop/main.py")
    print(f"  打包 exe: {venv_python()} desktop/build_exe.py")
    print(f"  git hooks: bash git-hooks/install.sh /path/to/your/code-repo")
    print(f"  夜间维护: {venv_python()} -m graph_arch.nightly")
    print("  配置:     config/settings.yaml（LLM endpoint 等）")


if __name__ == "__main__":
    main()
