#!/usr/bin/env python
"""Initialize BlenderLinker dependencies and install the addon."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


REQUIRED_PACKAGES = ["pip", "fastapi", "uvicorn", "pydantic"]


def run_command(command: list[str], label: str) -> subprocess.CompletedProcess:
    print(f"[RUN] {label}: {' '.join(command)}")
    result = subprocess.run(command, capture_output=True, text=True)
    if result.stdout.strip():
        print(result.stdout.strip())
    if result.stderr.strip():
        print(result.stderr.strip())
    if result.returncode != 0:
        raise RuntimeError(
            f"{label} failed with exit code {result.returncode}.\n"
            f"Command: {' '.join(command)}\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )
    return result


def load_config(config_path: Path) -> dict:
    if not config_path.exists():
        raise FileNotFoundError(
            f"Config not found: {config_path}\n"
            "Create config.json with key `blender_path` first."
        )
    with config_path.open("r", encoding="utf-8") as fp:
        data = json.load(fp)
    if "blender_path" not in data:
        raise KeyError("config.json must include key: blender_path")
    return data


def resolve_blender_executable(blender_path: str) -> Path:
    path = Path(blender_path)
    if path.is_file():
        return path

    if path.is_dir():
        candidates = [path / "blender.exe", path / "blender"]
        for candidate in candidates:
            if candidate.exists():
                return candidate

    raise FileNotFoundError(
        "Unable to find Blender executable. "
        "Set config.json blender_path to blender.exe or its install folder."
    )


def blender_query_runtime(blender_exe: Path) -> dict:
    expr = (
        "import bpy, json, sys;"
        "print(json.dumps({"
        "'python_executable': getattr(bpy.app, 'binary_path_python', None) or sys.executable,"
        "'addons_dir': bpy.utils.user_resource('SCRIPTS', path='addons', create=True),"
        "'version_short': '.'.join([str(bpy.app.version[0]), str(bpy.app.version[1])])"
        "}))"
    )
    result = run_command(
        [str(blender_exe), "--background", "--python-expr", expr],
        "Query Blender runtime",
    )

    output = "\n".join([result.stdout or "", result.stderr or ""])
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for line in reversed(lines):
        try:
            return json.loads(line)
        except json.JSONDecodeError:
            continue
    raise RuntimeError("Failed to parse runtime metadata from Blender output.")


def resolve_blender_python(blender_exe: Path, runtime: dict) -> Path:
    version_short = runtime.get("version_short", "")
    candidates = []
    if version_short:
        candidates.append(blender_exe.parent / version_short / "python" / "bin" / "python.exe")
        candidates.append(blender_exe.parent / version_short / "python" / "bin" / "python")
    candidates.append(blender_exe.parent / "python" / "bin" / "python.exe")
    candidates.append(blender_exe.parent / "python" / "bin" / "python")

    runtime_python = runtime.get("python_executable")
    if runtime_python:
        candidates.append(Path(runtime_python))

    for candidate in candidates:
        if candidate.exists():
            return candidate

    searched = "\n".join([str(item) for item in candidates])
    raise FileNotFoundError(
        "Cannot locate Blender python executable.\n"
        f"Searched:\n{searched}"
    )


def resolve_site_packages_dir(python_executable: Path) -> Path:
    py_root = python_executable.parent.parent
    candidates = [
        py_root / "Lib" / "site-packages",
        py_root / "lib" / "site-packages",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    # If folder does not exist yet, prefer Windows-style location and create it.
    target = candidates[0]
    target.mkdir(parents=True, exist_ok=True)
    return target


def verify_dependencies_in_blender(blender_exe: Path) -> None:
    expr = (
        "import fastapi, uvicorn, pydantic;"
        "print('BLENDER_DEPENDENCIES_OK')"
    )
    result = run_command(
        [str(blender_exe), "--background", "--python-expr", expr],
        "Verify dependencies in Blender",
    )
    output = "\n".join([result.stdout or "", result.stderr or ""])
    if "BLENDER_DEPENDENCIES_OK" not in output:
        raise RuntimeError(
            "Dependency verification failed inside Blender runtime. "
            "FastAPI/uvicorn/pydantic are still unavailable in Blender."
        )


def install_python_dependencies(python_executable: Path, blender_exe: Path) -> None:
    py = str(python_executable)
    site_packages = resolve_site_packages_dir(python_executable)
    print(f"[OK] Blender site-packages: {site_packages}")

    run_command([py, "-m", "ensurepip", "--upgrade"], "Ensure pip")
    run_command(
        [
            py,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--ignore-installed",
            "--target",
            str(site_packages),
            *REQUIRED_PACKAGES,
        ],
        "Install dependencies",
    )
    run_command(
        [py, "-c", "import fastapi, uvicorn, pydantic; print('DEPENDENCIES_OK')"],
        "Verify dependencies",
    )
    verify_dependencies_in_blender(blender_exe)


def install_addon(addons_dir: Path, addon_source: Path) -> Path:
    addons_dir.mkdir(parents=True, exist_ok=True)
    destination = addons_dir / addon_source.name
    shutil.copy2(addon_source, destination)
    print(f"[OK] Addon copied to: {destination}")
    return destination


def is_writable_directory(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        with probe.open("w", encoding="utf-8") as fp:
            fp.write("ok")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def resolve_addons_directory(runtime: dict) -> Path:
    primary = Path(runtime["addons_dir"])
    if is_writable_directory(primary):
        return primary

    appdata = os.environ.get("APPDATA")
    version_short = runtime.get("version_short", "4.2")
    if appdata:
        fallback = Path(appdata) / "Blender Foundation" / "Blender" / version_short / "scripts" / "addons"
        if is_writable_directory(fallback):
            print(f"[WARN] Default addons dir is not writable: {primary}")
            print(f"[OK] Using fallback addons dir: {fallback}")
            return fallback

    raise PermissionError(
        "No writable addons directory found. "
        f"Tried: {primary} and AppData fallback."
    )


def enable_addon(blender_exe: Path, module_name: str, addon_path: Path, scripts_root: Path) -> None:
    expr = "\n".join(
        [
            "import bpy",
            "import sys",
            f"module = '{module_name}'",
            f"scripts_root = r'{str(scripts_root)}'",
            f"addon_dir = r'{str(addon_path.parent)}'",
            "directories = bpy.context.preferences.filepaths.script_directories",
            "if scripts_root and not any(item.directory == scripts_root for item in directories):",
            "    item = directories.new()",
            "    item.name = 'BlenderLinkerScripts'",
            "    item.directory = scripts_root",
            "if addon_dir and addon_dir not in sys.path:",
            "    sys.path.append(addon_dir)",
            "bpy.utils.refresh_script_paths()",
            "if module not in bpy.context.preferences.addons:",
            "    bpy.ops.preferences.addon_enable(module=module)",
            "print('ADDON_ENABLED')",
            "try:",
            "    bpy.ops.wm.save_userpref()",
            "    print('PREFS_SAVED')",
            "except Exception as exc:",
            "    print('SAVE_PREFS_FAILED')",
            "    print(type(exc).__name__ + ':' + str(exc))",
        ]
    )
    result = run_command([str(blender_exe), "--background", "--python-expr", expr], "Enable addon")
    output = "\n".join([result.stdout or "", result.stderr or ""])
    if "ADDON_ENABLED" not in output:
        raise RuntimeError("Addon enable step did not complete successfully.")
    if "PREFS_SAVED" not in output:
        print(
            "[WARN] Addon enabled for current session but preferences were not saved. "
            "You may need write permission for Blender config directory."
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Setup BlenderLinker addon and dependencies.")
    parser.add_argument(
        "--config",
        default="config.json",
        help="Path to config.json (default: ./config.json).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    script_dir = Path(__file__).resolve().parent
    config_path = (script_dir / args.config).resolve() if not Path(args.config).is_absolute() else Path(args.config)
    addon_source = script_dir / "BlenderLinker.py"

    if not addon_source.exists():
        raise FileNotFoundError(f"Missing addon file: {addon_source}")

    config = load_config(config_path)
    blender_exe = resolve_blender_executable(config["blender_path"])
    print(f"[OK] Blender executable: {blender_exe}")

    runtime = blender_query_runtime(blender_exe)
    python_executable = resolve_blender_python(blender_exe, runtime)
    addons_dir = resolve_addons_directory(runtime)
    print(f"[OK] Blender python: {python_executable}")
    print(f"[OK] Addons directory: {addons_dir}")

    install_python_dependencies(python_executable, blender_exe)
    addon_target = install_addon(addons_dir, addon_source)
    enable_addon(
        blender_exe=blender_exe,
        module_name="BlenderLinker",
        addon_path=addon_target,
        scripts_root=addons_dir.parent,
    )
    print("[DONE] BlenderLinker setup completed.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        raise
