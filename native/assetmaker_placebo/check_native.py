"""只解析本项目C源码与锁定SDK头文件，不链接、不生成或加载候选DLL。

上游config.h.in仅作数据模板，校验后替换三个字段；不运行其Meson/CMake脚本。
所有生成文件放入新工作目录；Python建议以-I运行且cwd保持本项目目录。
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

CONFIG_SHA256 = "794973168952adf820920b189477cf021a6fc5e9ddd106ffef943dcd97f8d048"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vs-source", type=Path, required=True)
    parser.add_argument("--libplacebo-source", type=Path, required=True)
    parser.add_argument("--vulkan-headers", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--clang", default="clang")
    args = parser.parse_args(argv)
    # The compiler cwd is the source directory, not the caller's cwd.
    for name in ('vs_source', 'libplacebo_source', 'vulkan_headers', 'work_dir'):
        setattr(args, name, getattr(args, name).resolve())
    args.work_dir.mkdir(parents=False, exist_ok=False)
    include = args.work_dir / "include" / "libplacebo"
    include.mkdir(parents=True)
    headers = args.libplacebo_source / "src" / "include"
    raw = (headers / "libplacebo" / "config.h.in").read_bytes()
    if hashlib.sha256(raw).hexdigest() != CONFIG_SHA256:
        raise RuntimeError("libplacebo 7.387.0 config template mismatch")
    config = raw.decode("utf-8").replace("@majorver@", "7").replace("@apiver@", "387")
    config = config.replace("@extra_defs@", "#define PL_HAVE_VULKAN 1\n#define PL_HAVE_VK_PROC_ADDR 1")
    (include / "config.h").write_text(config, encoding="utf-8")
    source = Path(__file__).resolve().with_name("assetmaker_placebo.c")
    command = [args.clang, "-std=c17", "-fsyntax-only", "-Wall", "-Wextra",
        "-Werror=implicit-function-declaration", "-Werror=incompatible-pointer-types",
        "-I", str(args.work_dir / "include"), "-I", str(args.vs_source / "include"),
        "-I", str(headers), "-I", str(args.vulkan_headers / "include"),
        str(source), str(source.with_name("shared_gpu.c"))]
    result = subprocess.run(command, cwd=source.parent, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=90)
    report = {"command":command,"returncode":result.returncode,
              "stdout":result.stdout,"stderr":result.stderr,
              "validation":"syntax-only; no linking or DLL execution"}
    (args.work_dir / "result.json").write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding="utf-8")
    print(result.stdout, end="")
    print(result.stderr, end="")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
