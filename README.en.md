# BlenderLinker

BlenderLinker is a local integration tool built with a Blender Addon + FastAPI.  
It allows external agents/scripts to call Blender over HTTP, query runtime info, and execute Python code.

## Features

- Blender sidebar panel for `host/port` config and API server start/stop
- HTTP APIs:
  - `GET /blender/info`: returns Blender version and addon details
  - `POST /blender/execute`: executes plain-text Python script in Blender and returns results

## Project Structure

- `config.json`: Blender installation path
- `setup.py`: one-shot setup for dependencies + addon install/enable
- `BlenderLinker.py`: Blender addon source
- `prompt.md`: agent usage prompt
- `intro.md`: original requirement notes

## Requirements

- Windows
- Blender 4.2.x (validated on `4.2.10 LTS`)
- Python 3.8+ (to run `setup.py`)
- Recommended conda env: `threedim`

## Quick Start

1. Set Blender path in `config.json`

```json
{
  "blender_path": "C:\\Program Files\\Blender Foundation\\Blender 4.2"
}
```

2. Run setup (recommended in an Administrator terminal)

```powershell
conda run -n threedim python D:\dev\Reconnection2049\blenderLinker\setup.py
```

3. Start server in Blender UI

- Open: `View3D > Sidebar > BlenderLinker`
- Set Host/Port (default `127.0.0.1:8765`)
- Click `Start FastAPI`

## API Examples

### 1) Query Blender info

```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8765/blender/info"
```

### 2) Execute script (create a cube)

```powershell
$body = @{
  script = @'
import bpy
bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
obj = bpy.context.active_object
obj.name = "FromAPI"
print("Created:", obj.name)
result = {"name": obj.name, "location": tuple(obj.location)}
'@
  timeout_seconds = 30
} | ConvertTo-Json -Depth 6

Invoke-RestMethod -Method Post `
  -Uri "http://127.0.0.1:8765/blender/execute" `
  -ContentType "application/json" `
  -Body $body
```

## Response Fields

- `ok`: execution success flag
- `stdout` / `stderr`: script output streams
- `result`: value of `result` variable (stringified)
- On failure: `error_type`, `error_message`, `traceback`

## Troubleshooting

### 1) Missing `fastapi` or dependency import errors

- Re-run `setup.py`
- Confirm setup output contains:
  - `DEPENDENCIES_OK`
  - `BLENDER_DEPENDENCIES_OK`

### 2) `POST /blender/execute` returns missing `query.payload`

- Blender is likely loading an older addon build
- Re-run `setup.py`, restart Blender, and click `Start FastAPI` again

### 3) Connection refused / port not reachable

- Confirm Blender UI is open and FastAPI server is running
- Confirm host/port in Blender panel matches your request URL

## Security Notes

- `/blender/execute` runs arbitrary Python code. Use only in trusted local environments.
- Do not expose this API to public networks.
