# BlenderLinker

基于 Blender Addon + FastAPI 的本地联动工具。  
目标是让外部 Agent/脚本通过 HTTP 调用 Blender，查询信息并执行脚本。

## 功能

- 在 Blender 侧边栏提供 `host/port` 配置与服务启停按钮
- 提供 API：
  - `GET /blender/info`：返回 Blender 版本和插件详情
  - `POST /blender/execute`：执行传入的 Python 脚本文本并返回结果

## 目录结构

- `config.json`：Blender 安装路径配置
- `setup.py`：一键安装依赖并安装/启用插件
- `BlenderLinker.py`：Blender 插件源码
- `prompt.md`：给 Agent 的使用提示词
- `intro.md`：需求说明

## 环境要求

- Windows
- Blender 4.2.x（当前已验证：`4.2.10 LTS`）
- Python 3.8+（用于执行 `setup.py`）
- 推荐 Conda 环境：`threedim`

## 快速开始

1. 配置 Blender 路径（`config.json`）

```json
{
  "blender_path": "C:\\Program Files\\Blender Foundation\\Blender 4.2"
}
```

2. 安装（建议管理员终端）

```powershell
conda run -n threedim python D:\dev\Reconnection2049\blenderLinker\setup.py
```

3. 打开 Blender，在侧边栏启服务  

- 位置：`View3D > Sidebar > BlenderLinker`
- 设置 Host/Port（默认 `127.0.0.1:8765`）
- 点击 `Start FastAPI`

## API 示例

### 1) 查询 Blender 信息

```powershell
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8765/blender/info"
```

### 2) 执行脚本（创建 Cube）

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

## 返回字段说明

- `ok`：执行是否成功
- `stdout` / `stderr`：脚本标准输出与错误输出
- `result`：脚本中 `result` 变量的值（字符串化）
- 失败时返回：`error_type`、`error_message`、`traceback`

## 常见问题

### 1) `缺少 fastapi` 或启动时报依赖问题

- 重新运行 `setup.py`
- 确认输出中出现：
  - `DEPENDENCIES_OK`
  - `BLENDER_DEPENDENCIES_OK`

### 2) `POST /blender/execute` 返回 `query.payload` 缺失

- 说明 Blender 正在加载旧版插件文件
- 重新运行 `setup.py` 覆盖插件后，重启 Blender 并重新 `Start FastAPI`

### 3) 端口连接失败

- 确认 Blender UI 已打开且 FastAPI Server 已启动
- 检查端口是否与面板配置一致（默认 `8765`）

## 安全注意

- `/blender/execute` 会执行任意 Python 代码，请仅在可信本地环境使用
- 不建议对公网暴露该端口
