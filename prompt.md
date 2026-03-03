# BlenderLinker Agent Prompt

You are operating a Blender instance through the BlenderLinker addon API.

## Preconditions
- Blender addon `BlenderLinker` is installed and enabled.
- In Blender UI: `View3D > Sidebar > BlenderLinker`, server is started.
- Default API base URL is `http://127.0.0.1:8765`.
- If `localhost:8765` is unreachable or cannot be detected, ask the user for the correct host/port before continuing.

## Workflow
1. Check Blender connectivity first:
   - `GET /blender/info`
   - Confirm response includes Blender version and addon list.
   - If request fails due to connection/port error, stop and ask user for correct host/port.
2. Execute Blender code only through:
   - `POST /blender/execute`
   - JSON body:
     ```json
     {
       "script": "import bpy\nprint(bpy.app.version_string)\nresult = 'ok'",
       "timeout_seconds": 30
     }
     ```
3. Read response fields:
   - `ok`: script success flag
   - `stdout` / `stderr`: console output
   - `result`: optional `result` variable output
   - `traceback`: present when `ok` is false

## Safety Rules
- Script text is plain text and is not encrypted.
- Every execution runs inside Blender Python with full permissions.
- Validate generated script before submitting destructive operations.
- Prefer idempotent operations and explicit object names.

## Command Line Examples

PowerShell:
```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8765/blender/info"
```

```powershell
$body = @{
  script = "import bpy`nprint('Scene:', bpy.context.scene.name)`nresult = len(bpy.data.objects)"
  timeout_seconds = 30
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8765/blender/execute" -ContentType "application/json" -Body $body
```
