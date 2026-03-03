bl_info = {
    "name": "BlenderLinker",
    "author": "Codex",
    "version": (0, 1, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > BlenderLinker",
    "description": "Expose Blender controls through FastAPI.",
    "category": "System",
}

import contextlib
import io
import queue
import threading
import time
import traceback
from dataclasses import dataclass
from typing import Any, Callable

import addon_utils
import bpy
from bpy.props import IntProperty, StringProperty
from bpy.types import Operator, Panel

FASTAPI_ERROR: Exception | None = None
try:
    from fastapi import Body, FastAPI, HTTPException
    from pydantic import BaseModel, Field
    import uvicorn
except Exception as exc:  # pragma: no cover - depends on Blender python env.
    FASTAPI_ERROR = exc
    Body = None
    FastAPI = None
    HTTPException = None
    BaseModel = object
    Field = None
    uvicorn = None


if FASTAPI_ERROR is None:
    class ExecuteRequest(BaseModel):
        script: str = Field(..., min_length=1, description="Python script text to execute in Blender.")
        timeout_seconds: float = Field(30.0, gt=0.0, le=300.0)
else:
    class ExecuteRequest:
        pass


@dataclass
class MainThreadTask:
    callback: Callable[[], Any]
    done: threading.Event
    result: Any = None
    exception: Exception | None = None
    tb: str | None = None


class MainThreadExecutionError(RuntimeError):
    def __init__(self, message: str, tb: str | None = None) -> None:
        super().__init__(message)
        self.traceback_text = tb


_TASK_QUEUE: queue.Queue[MainThreadTask] = queue.Queue()
_TASK_PUMP_ENABLED = False
_TASK_PUMP_REGISTERED = False

_SERVER_LOCK = threading.Lock()
_SERVER_THREAD: threading.Thread | None = None
_SERVER_INSTANCE: Any = None
_SERVER_HOST = "127.0.0.1"
_SERVER_PORT = 8765
_API_APP: Any = None


def _task_pump() -> float | None:
    global _TASK_PUMP_REGISTERED

    for _ in range(16):
        try:
            task = _TASK_QUEUE.get_nowait()
        except queue.Empty:
            break

        try:
            task.result = task.callback()
        except Exception as exc:
            task.exception = exc
            task.tb = traceback.format_exc()
        finally:
            task.done.set()

    if _TASK_PUMP_ENABLED or not _TASK_QUEUE.empty():
        return 0.05

    _TASK_PUMP_REGISTERED = False
    return None


def _ensure_task_pump() -> None:
    global _TASK_PUMP_ENABLED, _TASK_PUMP_REGISTERED
    _TASK_PUMP_ENABLED = True
    if not _TASK_PUMP_REGISTERED:
        bpy.app.timers.register(_task_pump, first_interval=0.05, persistent=True)
        _TASK_PUMP_REGISTERED = True


def _disable_task_pump() -> None:
    global _TASK_PUMP_ENABLED
    _TASK_PUMP_ENABLED = False


def _submit_main_thread(callback: Callable[[], Any], timeout: float) -> Any:
    _ensure_task_pump()
    task = MainThreadTask(callback=callback, done=threading.Event())
    _TASK_QUEUE.put(task)

    if not task.done.wait(timeout):
        raise TimeoutError(f"Main-thread task timeout after {timeout:.2f}s.")

    if task.exception is not None:
        raise MainThreadExecutionError(str(task.exception), task.tb)

    return task.result


def _safe_json_value(value: Any, limit: int = 5000) -> Any:
    text = repr(value)
    if len(text) > limit:
        text = text[:limit] + "...<truncated>"
    return text


def _collect_addon_details() -> list[dict[str, Any]]:
    enabled = set(bpy.context.preferences.addons.keys())
    addons: list[dict[str, Any]] = []
    for module in addon_utils.modules():
        info = getattr(module, "bl_info", {}) or {}
        module_name = module.__name__
        addons.append(
            {
                "module": module_name,
                "enabled": module_name in enabled,
                "name": info.get("name", module_name),
                "version": list(info.get("version", [])),
                "blender": list(info.get("blender", [])),
                "category": info.get("category", ""),
                "description": info.get("description", ""),
                "location": info.get("location", ""),
                "doc_url": info.get("doc_url", ""),
                "tracker_url": info.get("tracker_url", ""),
                "warning": info.get("warning", ""),
            }
        )
    addons.sort(key=lambda item: item["name"].lower())
    return addons


def _collect_blender_info() -> dict[str, Any]:
    return {
        "blender_version_string": bpy.app.version_string,
        "blender_version": list(bpy.app.version),
        "build_platform": bpy.app.build_platform.decode("utf-8", errors="ignore")
        if isinstance(bpy.app.build_platform, bytes)
        else str(bpy.app.build_platform),
        "api_server": {
            "running": _is_server_running(),
            "host": _SERVER_HOST,
            "port": _SERVER_PORT,
        },
        "addons": _collect_addon_details(),
    }


def _execute_script(script: str) -> dict[str, Any]:
    started = time.time()
    stdout_buffer = io.StringIO()
    stderr_buffer = io.StringIO()
    globals_dict = {"__name__": "__main__", "bpy": bpy}
    locals_dict: dict[str, Any] = {}

    try:
        with contextlib.redirect_stdout(stdout_buffer), contextlib.redirect_stderr(stderr_buffer):
            compiled = compile(script, "<blenderlinker-script>", "exec")
            exec(compiled, globals_dict, locals_dict)

        result_value = locals_dict.get("result")
        return {
            "ok": True,
            "elapsed_seconds": round(time.time() - started, 4),
            "stdout": stdout_buffer.getvalue(),
            "stderr": stderr_buffer.getvalue(),
            "result": _safe_json_value(result_value) if "result" in locals_dict else None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "elapsed_seconds": round(time.time() - started, 4),
            "stdout": stdout_buffer.getvalue(),
            "stderr": stderr_buffer.getvalue(),
            "error_type": type(exc).__name__,
            "error_message": str(exc),
            "traceback": traceback.format_exc(),
        }


def _is_server_running() -> bool:
    return _SERVER_THREAD is not None and _SERVER_THREAD.is_alive()


def _build_api_app() -> Any:
    if FASTAPI_ERROR is not None:
        raise RuntimeError(f"FastAPI import failed: {FASTAPI_ERROR}")

    app = FastAPI(title="BlenderLinker API", version="0.1.0")

    @app.get("/blender/info")
    def blender_info() -> dict[str, Any]:
        try:
            return _submit_main_thread(_collect_blender_info, timeout=10.0)
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except MainThreadExecutionError as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "message": str(exc),
                    "traceback": exc.traceback_text,
                },
            ) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/blender/execute")
    def blender_execute(payload: ExecuteRequest = Body(...)) -> dict[str, Any]:
        try:
            return _submit_main_thread(
                lambda: _execute_script(payload.script),
                timeout=payload.timeout_seconds,
            )
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except MainThreadExecutionError as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "message": str(exc),
                    "traceback": exc.traceback_text,
                },
            ) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    return app


def _start_server(host: str, port: int) -> None:
    global _SERVER_THREAD, _SERVER_INSTANCE, _SERVER_HOST, _SERVER_PORT, _API_APP

    with _SERVER_LOCK:
        if _is_server_running():
            raise RuntimeError("Server already running.")
        if FASTAPI_ERROR is not None:
            raise RuntimeError(f"FastAPI import failed: {FASTAPI_ERROR}")

        if _API_APP is None:
            _API_APP = _build_api_app()

        config = uvicorn.Config(
            app=_API_APP,
            host=host,
            port=port,
            log_level="info",
            access_log=False,
        )
        server = uvicorn.Server(config=config)
        thread = threading.Thread(target=server.run, daemon=True, name="BlenderLinkerFastAPI")
        _ensure_task_pump()
        thread.start()

        _SERVER_INSTANCE = server
        _SERVER_THREAD = thread
        _SERVER_HOST = host
        _SERVER_PORT = port


def _stop_server() -> None:
    global _SERVER_THREAD, _SERVER_INSTANCE

    with _SERVER_LOCK:
        server = _SERVER_INSTANCE
        thread = _SERVER_THREAD
        if server is None or thread is None:
            _disable_task_pump()
            return

        server.should_exit = True
        thread.join(timeout=5.0)
        _SERVER_INSTANCE = None
        _SERVER_THREAD = None
        _disable_task_pump()


class BLENDERLINKER_OT_start_server(Operator):
    bl_idname = "blender_linker.start_server"
    bl_label = "Start FastAPI"

    def execute(self, context: bpy.types.Context) -> set[str]:
        host = context.window_manager.blender_linker_host
        port = context.window_manager.blender_linker_port
        try:
            _start_server(host, port)
            self.report({"INFO"}, f"BlenderLinker server started at http://{host}:{port}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class BLENDERLINKER_OT_stop_server(Operator):
    bl_idname = "blender_linker.stop_server"
    bl_label = "Stop FastAPI"

    def execute(self, _context: bpy.types.Context) -> set[str]:
        _stop_server()
        self.report({"INFO"}, "BlenderLinker server stopped.")
        return {"FINISHED"}


class BLENDERLINKER_PT_panel(Panel):
    bl_label = "BlenderLinker"
    bl_idname = "BLENDERLINKER_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "BlenderLinker"

    def draw(self, context: bpy.types.Context) -> None:
        layout = self.layout
        wm = context.window_manager

        layout.prop(wm, "blender_linker_host")
        layout.prop(wm, "blender_linker_port")

        row = layout.row()
        if _is_server_running():
            row.operator(BLENDERLINKER_OT_stop_server.bl_idname, icon="CANCEL")
        else:
            row.operator(BLENDERLINKER_OT_start_server.bl_idname, icon="PLAY")

        if FASTAPI_ERROR is not None:
            layout.label(text="FastAPI deps missing. Run setup.py.", icon="ERROR")
        elif _is_server_running():
            layout.label(text=f"Running: http://{_SERVER_HOST}:{_SERVER_PORT}", icon="CHECKMARK")
        else:
            layout.label(text="Stopped", icon="PAUSE")


CLASSES = (
    BLENDERLINKER_OT_start_server,
    BLENDERLINKER_OT_stop_server,
    BLENDERLINKER_PT_panel,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)

    bpy.types.WindowManager.blender_linker_host = StringProperty(
        name="Host",
        default="127.0.0.1",
    )
    bpy.types.WindowManager.blender_linker_port = IntProperty(
        name="Port",
        default=8765,
        min=1,
        max=65535,
    )


def unregister() -> None:
    _stop_server()

    if hasattr(bpy.types.WindowManager, "blender_linker_host"):
        del bpy.types.WindowManager.blender_linker_host
    if hasattr(bpy.types.WindowManager, "blender_linker_port"):
        del bpy.types.WindowManager.blender_linker_port

    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
