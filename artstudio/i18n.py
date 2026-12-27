"""Server/CLI message localisation (en, zh-CN).

Errors carry a stable `code` (StudioError.code / GenerationError.code). Messages without an explicit code
are matched against known English templates below, so existing raise sites are translated too.
Unknown messages fall back to English. Original English detail is appended for support/debugging.
"""
from __future__ import annotations

import re

SUPPORTED = ("en", "zh-CN")

CODES = {
    "provider_unavailable": "生成服务不可用", "missing_models": "服务器上缺少所需模型", "missing_nodes": "服务器上缺少所需节点",
    "invalid_values": "工作流参数值无效", "invalid_workflow": "ComfyUI 拒绝了该工作流", "execution_error": "生成执行失败",
    "timeout": "生成超时", "unreachable": "无法连接 ComfyUI", "budget_exceeded": "已超出生成预算", "no_outputs": "没有可取回的输出",
    "bad_request": "请求无效", "invalid_path": "路径无效", "folder_picker_unavailable": "无法打开系统文件夹选择器，请手动输入路径", "engine_error": "像素引擎错误", "environment": "运行环境不符合要求", "sample_missing": "缺少示例素材",
    "not_procedural": "不是程序化素材", "pack_missing": "缺少本地素材包", "charkit_base_missing": "缺少 Craftpix 基础角色素材包（需本地解压到 assets_local/craftpix-base 或已配置的本地素材目录，不随仓库分发）", "document_missing": "找不到引擎文档（可回放配方重建）", "conflict": "数据已被其他操作修改，请刷新后重试",
    "blender_missing": "未安装或未配置 Blender 5.3+（studio.config.json 的 blender_bin）", "blender_too_old": "Blender 版本过低，需要 5.3+",
    "scipy_missing": "工作室的 Python 缺少 scipy（pip install -e .[3d]）", "python_missing": "找不到 char3d.python_bin 指定的 Python",
    "step_failed": "流水线步骤执行失败（查看运行目录里的日志）", "bad_result": "流水线步骤没有产出预期文件", "script_missing": "缺少流水线脚本",
    "char3d_missing": "该角色还没有 3D 流水线（先运行 char3d create）", "human_only": "这是人工决定：请在工作室界面操作，或在命令行加 --i-am-human",
    "review_reason_required": "返工至少需要一个原因码或一个图上标注", "not_implemented": "该功能尚未实现",
    "no_change": "修改没有带来任何变化（参数和快速编辑都相同）", "calls_required": "该素材由调用列表绘制：重做需要提供完整的新调用列表 calls",
    "bad_key": "API 密钥格式不对（包含换行、空格或非英文字符）", "key_again": "服务器地址变了，请重新填写 API 密钥（已保存的密钥不会发给新的服务器）",
    "auth_failed": "密钥被拒绝，或没有权限", "not_found": "地址不存在，请检查接口地址", "rate_limited": "服务限流，请稍后再试", "http_error": "服务返回错误",
    "bad_response": "服务返回的内容无法识别", "no_reference_support": "该生成服务不支持参考图，请换一个", "daily_limit": "已达到你设置的每日调用上限，可在「AI 流程」里调整",
    "setting_locked": "该设置由环境变量指定，请在那里修改", "local_only": "只能在运行工作室的那台电脑上操作", "bad_config": "studio.config.json 不是有效的 JSON，请先修复或移走",
    "disk_full": "磁盘空间不足", "download_failed": "下载失败", "install_failed": "安装步骤失败，详情见日志", "no_cuda": "PyTorch 无法使用你的显卡：请更新显卡驱动，或在设置里换用较旧的 PyTorch 版本（如 cu126）后重新安装",
    "comfy_missing": "这台电脑上还没有安装或接入 ComfyUI", "comfy_crashed": "ComfyUI 启动后立即退出", "remote_comfy": "ComfyUI 地址指向另一台电脑；要在本机启动，请改为 http://127.0.0.1:8188",
    "not_managed": "这个 ComfyUI 不是由工作室启动的，请在它自己的窗口里关闭", "triposr_missing": "还没有安装 TripoSR（系统与设置 → 环境部署）",
    "pickle_model": "这种格式的文件在加载时可以执行代码。建议使用 .safetensors；若信任来源，可确认后继续", "exists": "已经存在", "busy": "正在进行中，请稍候",
    "nothing_selected": "请至少选择一个素材", "bad_remix": "这个步骤无法执行", "remix_asset_missing": "请为这一步选择素材", "bad_mesh": "模型文件不可用", "gone": "这张图已不再保存",
    "no_description": "请先写下描述", "confirm_mismatch": "需要确认", "linked_readonly": "链接素材是只读的，请先创建可编辑副本",
    "not_redoable": "该素材没有可修改的配方参数，请重新绘制一个", "version_incomplete": "这个版本无法恢复（缺少帧文件），请恢复标注为「before redo」的版本",
}

# (regex on the English message, Chinese template using regex groups)
PATTERNS = [
    (r"^Unknown project (.+)$", "项目不存在：{0}"), (r"^Unknown asset (.+)$", "素材不存在：{0}"),
    (r"^Unknown character (.+)$", "角色不存在：{0}"), (r"^Unknown job$", "任务不存在"), (r"^Unknown version$", "版本不存在"),
    (r"^Unknown builder (.+?)\.", "未知的生成器：{0}"), (r"^Unknown workflow (.+)$", "未知的工作流：{0}"),
    (r"^Unknown provider (.+)$", "未知的生成服务：{0}"), (r"^Unknown frame op (.+)$", "未知的帧操作：{0}"),
    (r"^Project name must be 1-120 characters$", "项目名称须为 1 至 120 个字符"), (r"^Project already exists$", "项目已存在"),
    (r"^Frame index out of range$", "帧序号超出范围"), (r"^An animation needs at least one frame$", "动画至少需要一帧"),
    (r"^duration_ms must be 1..60000$", "帧时长须在 1 至 60000 毫秒之间"), (r"^pivot must lie inside the canvas$", "锚点必须位于画布内"),
    (r"^Master '(.+)' is locked.*$", "“{0}”方向的母版已锁定，请使用“替换母版”并填写原因"),
    (r"^Replacing a locked master requires a reason$", "替换已锁定的母版需要填写原因"), (r"^Unlocking requires a reason$", "解锁需要填写原因"),
    (r"^Direction (.+) not in (.+)$", "方向 {0} 不在 {1} 中"), (r"^No frames$", "没有帧"), (r"^Empty frames: (.+)$", "存在空白帧：{0}"),
    (r"^File not found: (.+)$", "文件不存在：{0}"), (r"^Unsupported file type (.+)$", "不支持的文件类型：{0}"),
    (r"^Upload too large$", "上传文件过大"), (r"^Empty upload$", "上传内容为空"), (r"^Unreadable image: (.+)$", "无法读取图片：{0}"),
    (r"^ffmpeg is not installed.*$", "未安装或未配置 ffmpeg，无法导入视频"), (r"^ffmpeg failed: (.+)$", "ffmpeg 处理失败：{0}"),
    (r"^Background is not a solid colour or checkerboard.*$", "背景不是纯色或棋盘格；请指定颜色或使用外部抠图工具"),
    (r"^Sheet has no visible pixels.*$", "精灵表没有可见像素（背景是否透明？）"), (r"^No sprites found$", "未找到精灵"),
    (r"^Batch jobs require an explicit generation budget.*$", "批量任务必须设定生成预算（budget=N）"),
    (r"^Generation budget exhausted \((\d+)/(\d+)\).*$", "生成预算已用完（{0}/{1}）"),
    (r"^Only failed or cancelled jobs can be retried$", "只能重试失败或已取消的任务"),
    (r"^Not an API-format workflow.*$", "不是 API 格式的工作流。请在 ComfyUI 中使用“导出（API）”"),
    (r"^No output node found.*$", "工作流中没有输出节点（SaveImage/PreviewImage 等）"),
    (r"^Workflow input '(.+)' requires an image$", "工作流输入“{0}”需要图片"), (r"^Missing required workflow input '(.+)'$", "缺少必填的工作流输入“{0}”"),
    (r"^Provider '(.+)' unavailable: (.+)$", "生成服务“{0}”不可用：{1}"), (r"^ComfyUI unreachable at (\S+?): .*$", "无法连接 {0} 上的 ComfyUI"),
    (r"^Timed out after (\d+)s$", "{0} 秒后超时"), (r"^Select one or more animation assets$", "请选择一个或多个动画素材"),
    (r"^Atlas would be (\d+)x(\d+); exceeds max (\d+).*$", "图集尺寸 {0}x{1} 超过上限 {2}，请拆分导出或减少帧数"),
    (r"^unknown tool '(.+)'.*$", "未知的引擎工具：{0}"), (r"^row (\d+) col (\d+): character '(.+)' is not in the legend$", "第 {0} 行第 {1} 列：字符“{2}”不在图例中"),
    (r"^Daily limit reached \((\d+) generation calls\).*$", "已达到每日上限（{0} 次调用），可在「AI 流程」里调整"), (r"^(.+) must be a number$", "“{0}”需要填写数字"),
    (r"^(.+) must be between (\S+) and (\S+)$", "“{0}”须在 {1} 到 {2} 之间"), (r"^(.+): file not found: (.+)$", "“{0}”：找不到文件 {1}"),
    (r"^(.+): (.+) does not look like the right program$", "“{0}”：{1} 看起来不是对应的程序"), (r"^(.+): this folder does not exist: (.+)$", "“{0}”：文件夹不存在 {1}"),
    (r"^(.+) must be a full path$", "“{0}”需要填写完整路径"), (r"^(.+) must start with http:// or https://$", "“{0}”必须以 http:// 或 https:// 开头"),
    (r"^Give the (.+) a name$", "请填写名称"), (r"^Enter the model name$", "请填写模型名称"), (r"^Enter a name$", "请填写名称"), (r"^(.+) is not valid JSON.*$", "“{0}”不是有效的 JSON"),
    (r"^This is not a ComfyUI folder .*: (.+)$", "这不是 ComfyUI 文件夹（应包含 main.py、nodes.py 和 comfy/）：{0}"), (r"^This install is already running$", "已经在安装中"),
    (r"^Not enough disk space: about (\d+) GB needed, (\S+) GB free.*$", "磁盘空间不足：约需 {0} GB，剩余 {1} GB。请在设置里更换安装位置"), (r"^Not enough disk space: (.+) needed, (.+) free on (.+)$", "磁盘空间不足：需要 {0}，{2} 剩余 {1}"),
    (r"^Step (\d+) \((.+?)\): (.+)$", "第 {0} 步（{1}）：{2}"), (r"^Nothing is visible any more after these steps$", "执行这些步骤后画面已经空了"), (r"^AI redraw takes up to 16 frames; this animation has (\d+)\..*$", "AI 改图最多支持 16 帧，这个动画有 {0} 帧。请先用「选取帧」步骤另存一份"),
    (r"^Write what should change$", "请写下想改什么"), (r"^Give the look a name$", "请给风格起个名字"), (r"^Add at least one step first$", "请先添加至少一个步骤"), (r"^There already is a collection “(.+)”$", "已经有名为「{0}」的集合"),
    (r"^Only \.safetensors, \.sft and \.gguf files are accepted$", "只接受 .safetensors、.sft 和 .gguf 文件"), (r"^(.+) is already there$", "{0} 已经存在"), (r"^Cannot reach (\S+): (.+)$", "无法连接 {0}：{1}"),
    (r"^No answer from (\S+) within (\S+) s$", "{0} 在 {1} 秒内没有响应"), (r"^HTTP (\d+) from (\S+): (.+)$", "{1} 返回错误 {0}：{2}"), (r"^No API key yet.*$", "还没有填写 API 密钥（系统与设置 → API 与接口）"),
    (r"^Open the studio at / first.*$", "请先从首页打开工作室（缺少会话 Cookie）"), (r"^missing field (.+)$", "缺少字段：{0}"),
]
_COMPILED = [(re.compile(p), z) for p, z in PATTERNS]


def normalize(lang: str | None) -> str:
    if not lang:
        return "en"
    lang = lang.split(",")[0].strip()
    return "zh-CN" if lang.lower().startswith("zh") else "en"


_TERMS: dict[str, str] = {}


def _term(text: str | None) -> str:
    """Names of settings and remix steps inside a message, and a message inside a message ("Step 2 (Outline): …")."""
    if not _TERMS:
        from .remix import OPS
        from .settings import SPEC
        _TERMS.update({s.label[0]: s.label[1] for s in SPEC}, **{o.label: o.zh for o in OPS.values()})
    text = text or ""
    return _TERMS.get(text) or next((z.format(*m.groups()) for rx, z in _COMPILED if (m := rx.match(text))), text)


def localize(message: str, code: str | None = None, lang: str = "en") -> str:
    if normalize(lang) == "en":
        return message
    for rx, zh in _COMPILED:
        m = rx.match(message)
        if m:
            return zh.format(*[_term(g) for g in m.groups()])
    if code and code in CODES:
        return f"{CODES[code]}（{message}）"
    return message


def localize_exc(exc: Exception, lang: str = "en") -> str:
    return localize(str(exc), getattr(exc, "code", None), lang)
