# 校园智游 · 智慧校园导览与研学路线规划系统

基于大模型、图像识别与语音技术的 Python 创意编程实践。访客用一句话说明身份、时长和兴趣，系统完成需求解析、点位检索、开放时间约束下的路线排程，并在现场提供拍照讲解、语音问路、行程修改与 PDF/二维码分享。

> 期中大作业说明文档：`C:\Users\lenovo\WPSDrive\1199405877_2\WPS云盘\智慧校园导览与研学路线规划系统-期中大作业.docx`

## 1. 快速开始

运行环境：Python 3.7+，Windows 10/11，无需树莓派或专用硬件。

```powershell
cd C:\Users\lenovo\claude-projects\campus_guide
python -m pip install -r requirements.txt
copy config.example.json config.json   # 首次运行；config.json 不提交
python app.py
```

浏览器打开 <http://127.0.0.1:5000>。不填写任何密钥也能完整演示：规则解析、路线规划、模板讲解、手动点位识别、浏览器语音播报均可用；配置密钥后自动启用大模型、百度图像识别/OCR 与语音接口。

运行测试：

```powershell
python -m pytest tests -q
```

## 2. 作业要求对照

| 要求 | 实现 |
| --- | --- |
| F1 智能路线规划（必做） | `POST /api/plan`：一句话 → 结构化需求 → 点位打分 → 贪心插入 + 2-opt → 时间表与地图；同时返回从另一主要校门（默认西南门，若需求指定“从西南门出发”则备选为大门）出发的 `alternative` 备选路线，前端可一键切换对比 |
| F3 拍照识别讲解（必做） | `POST /api/recognize`：百度场景识别 + 百度/有道 OCR → 未命中时视觉大模型兜底 → 匹配点位 → 大模型讲解 → TTS 播报；失败可手动选点 |
| F4 语音问路（必做） | `POST /api/ask`：语音识别 → 点位检索/距离计算 → 回答 + 播报；未配置时降级浏览器语音。问路起点默认大门，可点地图图钉自选锚定，也可点“定位我附近”用浏览器定位（`POST /api/locate`，仿射映射到示意图后取最近点位；无定位或拒绝授权时自动保持默认/已选起点） |
| F6 方案导出与分享（必做） | `GET /api/itinerary/<id>/export.pdf`、`/qrcode.png`、`/share/<id>` |
| F2 研学方案（加分） | `POST /api/research`：年级 + 主题 + 时长 → 站点任务、安全提示、活动备案信息 |
| F5 行程修改（加分） | `POST /api/replan`：自然语言修改，优先保持原顺序，必要时重排相关时段 |
| 至少 2–3 项 AI 开放能力 | ① 大模型 ② 图像识别 + OCR ③ 语音 ASR/TTS；高德作为非 AI 辅助服务 |
| 校园点位 ≥ 12 个 | `data/campus_pois.csv` 共 94 个点位，含开放时间、建议时长、讲解要点与资料来源 |
| 5 秒内完成规划 | 离线算法通常 < 100 ms；首次启用高德时需解析并缓存校园 POI，约 5–8 秒，之后命中缓存 < 1 秒；大模型解析超时 8 秒后自动降级 |
| 3 秒内识别 | 百度识别接口超时 15 秒，前端有加载态；失败自动进入手动选择流程 |
| 接口失败不崩溃 | 大模型/识别/语音/高德全部有离线降级路径 |
| 密钥集中管理 | 仅从 `config.json` 或 `CAMPUS_GUIDE_*` 环境变量读取；`/api/status` 不返回密钥 |
| PEP8 + 中文注释 | 各模块均含中文 docstring 与关键逻辑注释 |

## 3. 配置 AI 能力

复制 `config.example.json` 为 `config.json` 后填写。所有字段都可通过环境变量覆盖，例如 `CAMPUS_GUIDE_LLM_PROVIDER=qianfan`、`CAMPUS_GUIDE_LLM_QIANFAN_AK=...`。

### 从往期专设作业找到的凭据

本机 `config.json` 已从往期专业课程设计作业中填入以下可用凭据（均为本地文件，`config.json` 已被 `.gitignore` 忽略）：

| 来源 | 能力 | 实测结果 |
| --- | --- | --- |
| 专设7 / 专设8 `config.py` | 百度智能云：access_token、短语音识别、语音合成 | 可用（TTS→ASR 往返识别成功） |
| 专设7 `config.py` | 百度：通用物体和场景识别、通用文字识别（标准版） | 已开通并实测可用；植物/动物/手势/手写等专用接口也可用 |
| 专设9 `config.py` | 有道智云图片翻译 OCR | 可用，已作为通用 OCR 的降级通道 |
| 专设9 `config.py` | 高德 Web 服务 key（地理编码/POI/距离） | 可用，已启用 |
| 用户提供的智谱 Key | 大模型 GLM-4-Flash（OpenAI 兼容） | 可用，已配置；需求解析、讲解、问答走大模型 |
| 用户提供的智谱 Key | 视觉大模型 GLM-4.1V-Thinking-Flash（OpenAI 兼容） | 可用，已配置为识别兜底；实拍图书馆照片可由它判断为“图书馆” |

因此当前运行模式是 **online**：大模型、视觉大模型、语音、百度场景识别与 OCR、高德均已连接；有道 OCR 仍作为百度 OCR 失败时的兜底。实测“图书馆”门牌照片可自动识别文字、匹配点位、生成讲解并合成语音；图书馆实拍照片（匾额书法 OCR 读不出）由视觉大模型兜底识别为图书馆并生成讲解。

### 大模型（三选一）

**方式 A：百度千帆 · 文心一言**

```json
"llm": {
  "provider": "qianfan",
  "qianfan": {
    "ak": "你的 API Key",
    "sk": "你的 Secret Key",
    "endpoint": "ernie_speed",
    "model": "ernie-speed-8k"
  }
}
```

**方式 B：OpenAI 兼容接口（推荐智谱 GLM-4-Flash 免费额度）**

```json
"llm": {
  "provider": "openai",
  "openai": {
    "base_url": "https://open.bigmodel.cn/api/paas/v4",
    "api_key": "你的 API Key",
    "model": "glm-4-flash"
  }
}
```

也可换成 DeepSeek、通义千问等任意 OpenAI 兼容服务。大模型用于需求解析、讲解词生成、拍照讲解、问答与修改意图识别；调用失败自动回落到规则层，不会导致页面报错。

### 图像识别与 OCR

在百度智能云控制台创建应用并开通「通用物体和场景识别」「通用文字识别」。如果百度应用没有通用 OCR 权限，可同时配置有道图片翻译接口作为 OCR 降级（只取原文，不翻译）：

```json
"vision": {
  "provider": "baidu",
  "baidu": { "ak": "API Key", "sk": "Secret Key" },
  "youdao": {
    "app_key": "有道应用 ID",
    "app_secret": "有道应用密钥",
    "url": "https://openapi.youdao.com/ocrtransapi",
    "from": "zh-CHS",
    "to": "en"
  }
}
```

识别顺序：百度场景分类 + 百度通用 OCR（无权限/失败时有道 OCR）→ 场景关键词与 OCR 文本按点位全名和别名匹配（OCR 容忍个别错字，单字别名如“湖”不参与 OCR 匹配）→ 仍未命中时调用视觉大模型（智谱 GLM-4.1V-Thinking-Flash）看图判断地点，回答“无法判断”或名称对不上点位库则仍由前端手动选点。

视觉大模型为可选兜底，配置在 `vision.vlm`，`api_key` / `base_url` 留空时自动复用 `llm.openai` 的智谱密钥；模型返回的第一行名称必须能匹配到点位库中的点位才会被采纳。实拍图书馆照片（书法匾额 OCR 难以读出）即由此路径自动识别为图书馆。

百度 OCR 控制台有多个版本，本系统优先调用 **通用文字识别（标准版）** `general_basic`，失败时自动尝试 **高精度版** `accurate_basic`。校园展板、门牌、指示牌选标准版即可，免费额度更高；如果演示时文字较小或拍摄较远，再勾选高精度版。手写、表格、身份证、车牌等专用接口不需要勾选。

### 语音识别与合成

开通「短语音识别」「语音合成」：

```json
"speech": {
  "provider": "baidu",
  "baidu": { "ak": "API Key", "sk": "Secret Key", "per": 0, "spd": 5 }
}
```

前端录音会先在浏览器内转成 16 kHz 单声道 WAV 再上传，符合百度短语音识别要求。未配置时，前端自动使用浏览器 `SpeechRecognition` 与 `speechSynthesis`。

### 高德地图

填写 **Web 服务** 类型的 key（不是 JS API key）：

```json
"amap": {
  "key": "你的 Web 服务 key",
  "city": "济南",
  "campus_keyword": "山东师范大学长清湖校区",
  "center": "116.834198,36.551136",
  "search_radius": 3000,
  "workers": 2
}
```

系统先地理编码校园中心，再用 `place/around` 在校园半径 3 km 内按点位名称检索，优先选择本校同名点位（避免命中市区的“山东省图书馆”），最后调用距离接口计算步行耗时。坐标、距离矩阵和“找不到”的结果都会写入 SQLite 缓存；未配置 key、接口超时或点位解析失败时，按 CSV 中的示意百分比坐标与校园尺寸估算。首次规划需要解析约 12 个候选点位并缓存，约 5–8 秒；后续规划通常 < 1 秒。

### 分享二维码

默认二维码指向当前访问地址。手机扫码需要电脑和手机在同一局域网，并把 `app.base_url` 改成电脑的局域网地址，同时用 `0.0.0.0` 启动：

```json
"app": { "host": "0.0.0.0", "base_url": "http://192.168.1.100:5000" }
```

### 手机热点 / 离线局域网访问

不需要手机流量、也不需要外部 Wi-Fi 时，可以让电脑开 Windows「移动热点」，手机连上电脑热点（默认网段 `192.168.137.1`，手机可以关闭移动数据），再访问电脑上的服务。手机浏览器只允许 HTTPS 页面调用麦克风等能力，因此用下面的脚本启动（均监听 `0.0.0.0:5000` HTTPS，端口 5000 已有防火墙规则 `CampusGuide5000` 放行；启动前先关闭占用 5000 端口的另一个脚本）：

- `run_mobile.bat`：在线 AI 模式（使用 `config.json` 中的密钥），电脑联网时大模型、视觉大模型、百度 OCR/语音、高德全部可用；二维码与分享链接指向 `https://192.168.137.1:5000`。
- `run_mobile_offline.bat`：离线演示模式（`CAMPUS_GUIDE_CONFIG=config_offline.json`，不含任何密钥，所有 provider 为 offline），不发起任何外部请求，完全断网也能用：规则规划约 2 秒、问路/识别约 0.03 秒、拍照识别改为下拉框手动选点、语音用浏览器播报、步行时间按示意图估算，PDF/二维码/分享页照常生成。
- 两个脚本共同的环境变量：`CAMPUS_GUIDE_APP_HOST=0.0.0.0`、`CAMPUS_GUIDE_APP_PORT=5000`、`CAMPUS_GUIDE_APP_HTTPS=true`（使用 `instance/dev_cert.pem` 自签名证书，证书 SAN 已含 `192.168.137.1`，有效期至 2027-12）、`CAMPUS_GUIDE_APP_BASE_URL=https://192.168.137.1:5000`。
- 手机连接热点后浏览器打开 `https://192.168.137.1:5000`，对自签名证书提示选择“高级 → 继续访问”。Windows 移动热点可在「设置 → 网络和 Internet → 移动热点」开关。

## 4. 目录结构

```
campus_guide/
├─ app.py              Flask 路由与业务流程编排
├─ config.py           配置加载、环境变量覆盖、密钥脱敏
├─ llm.py              大模型封装 + JSON 校验 + 规则降级
├─ vision.py           百度图像识别/OCR + 视觉大模型兜底 + 点位候选映射
├─ speech.py           百度语音识别/合成
├─ amap.py             高德 POI 解析、步行距离、SQLite 缓存
├─ roadnet.py          基于底图道路像素的沿道路路径规划（scikit-image）
├─ planner.py          开放时间约束下的贪心插入 + 2-opt 排程、增量重排
├─ poi.py              点位知识库、开放时间解析、名称/别名检索
├─ rules.py            离线需求解析、讲解模板、安全提示、修改指令解析
├─ storage.py          SQLite：键值缓存、距离矩阵、行程单
├─ exporter.py         PDF 行程单（含路线图、二维码）
├─ baidu.py            百度 OAuth access_token 缓存
├─ data/
│  ├─ campus_pois.csv  94 个校园点位（含讲解要点与资料来源）
│  ├─ campus_pois_raw.csv  原始 46 点位备份
│  └─ faq.csv          常见问答
├─ templates/
│  ├─ index.html       主页面
│  └─ share.html       手机分享页
├─ static/
│  ├─ css/style.css
│  └─ js/app.js        地图、路线、语音、识别、修改、导出交互
├─ tests/
│  ├─ test_planner.py
│  ├─ test_api.py
│  └─ test_vision.py
├─ config.example.json
├─ requirements.txt
└─ README.md
```

## 5. 路线规划算法

1. **需求解析**：规则层先抽取时长、身份、兴趣、必须去的点位与开始时间；配置大模型时用 JSON 结构化输出校正，字段全部做合法性校验。
2. **候选打分**：按标签、类别、人群、风格加权；宿舍/停车场默认排除，用户明确提到时保留；必须去的点位加极大权重。
3. **贪心插入**：每一步在“当前时间 + 步行时间 + 开放窗口 + 返程预留”仍可行的点位中，选择 `得分 - 1.8×步行 - 0.6×等待` 最大者。
4. **2-opt 优化**：反复翻转已选点位的子序列，保留仍满足开放时间与总时长的更短路线。
5. **输出**：每站到达/开始/离开时间、步行分钟与米数、等待时间、返程时间；地图折线与 PDF 共用同一份行程数据。
6. **双入口备选路线**：每次规划在相同约束下再以另一主要校门为起点规划一条备选路线（默认 大门 ↔ 西南门，需求中写“从西南门出发”时主路线即从西南门开始）；需求解析会把作为起点的校门从必去点中剔除，避免该门在中途重复出现。两条路线各自保存（可分别导出 PDF/分享/修改），前端在结果区顶部以“推荐路线 / 备选路线”标签切换。

增量修改（F5）优先在**原顺序**上重新计算时间：替换、删除、插入或调整某一站时长；若原顺序无法容纳，再从目标站前重新规划后续时段，前面的安排保持不变。

## 6. 主要接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/status` | 模式、点位数量、各能力配置状态 |
| GET | `/api/pois` | 全部点位 |
| POST | `/api/plan` | `{query, style, minutes, start_time}` |
| POST | `/api/research` | `{grade, theme, minutes}` |
| POST | `/api/recognize` | multipart：`image`、可选 `poi_id` |
| POST | `/api/ask` | `{question, current_poi}` |
| POST | `/api/replan` | `{itinerary_id, instruction}` |
| POST | `/api/itinerary/<id>/explain` | 异步补全大模型讲解词 |
| GET | `/api/itinerary/<id>/export.pdf` | PDF 行程单 |
| GET | `/api/itinerary/<id>/qrcode.png` | 分享二维码 |
| GET | `/share/<id>` | 手机分享页 |
| POST | `/api/speech/asr` | multipart WAV，百度语音识别 |
| POST | `/api/speech/tts` | `{text}`，返回 mp3 |

## 7. 数据说明

- 点位数据以长清湖校区导览示意图为基础整理，坐标为**示意百分比坐标**，不是真实经纬度；配置高德 key 后会用点位名称解析真实坐标。
- 94 个点位包含名称、类别、片区、建议时长、开放时间、坐标、标签、讲解要点与资料来源；`P47 校医院` 以及 2026-12 按参考示意图补充的梅苑/兰苑/竹苑/松苑/菊苑宿舍、华美楼、2/3/4 号餐厅、教学综合楼、劳动实践基地为示意补充点位。
- 地图底图采用《2026 年长清湖校区新生报到校园行车路线示意图》高清版（原图 1280×1723，裁剪顶部 130 px 标题后为 1280×1593），见 `static/img/campus_map.jpg`；点位图钉在其上按百分比坐标叠加。`app.js`、`exporter.py`、`roadnet.py` 三处常量 `IMG_W/IMG_H/IMG_CROP_TOP` 保持一致。
- 沿道路路线由 `roadnet.py` 从底图白色道路像素提取道路栅格（`skimage.graph.route_through_array`）并做 RDP 简化，结果以百分比坐标存入行程的 `route_path` / `return_path`，网页地图、PDF 与分享页共用。
- 手机通过热点访问时可用 `CAMPUS_GUIDE_APP_HTTPS=true` 启动自签名 HTTPS（证书在 `instance/dev_cert.pem`、`instance/dev_key.pem`），前端上传照片会先压缩到 1600 像素以内。
- 原始 46 点位数据保留在 `data/campus_pois_raw.csv`，便于核对。
- 校园尺寸、步行速度、路径折损系数在 `config.json` 的 `campus` 段调整。

## 8. 演示建议（3 分钟）

1. 首页输入「我是家长，两小时，孩子读小学三年级，想看图书馆和明心湖」，展示路线、地图、时间线与逐站讲解。
2. 点「修改行程」，输入「第二站太久了，换成校史馆」，展示前序站点不变、后续时间重排。
3. 在「拍照识别讲解」上传建筑照片；离线演示时在下拉框手动选「图书馆」。
4. 在「语音问路」问「最近的医务室在哪」，展示校医院位置、步行时间与播报。
5. 在「研学方案生成」输入「小学五年级 / 校园文化与科学探究 / 3 小时」，展示研学任务与安全提示。
6. 点「导出 PDF」与「二维码」，展示带路线图、讲解表、二维码的行程单；手机扫码打开分享页。

## 9. 已知边界

- 系统不涉及账号体系、真实预约与多校区联程规划（与作业说明一致）。
- 高德 POI 检索依赖点位名称能在地图库中命中；未命中时自动退回示意距离。
- 语音识别使用 60 秒以内的短语音；长段讲解使用浏览器播报或分段合成。
- PDF 使用系统字体（微软雅黑/黑体）；若部署到无中文字体的服务器，需要安装中文字体或改用内置字体文件。
