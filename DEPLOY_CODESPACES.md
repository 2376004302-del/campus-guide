# 部署到 GitHub Codespaces（不用绑卡，电脑不在身边时手机也能访问）

原理：Codespaces 在 GitHub 云端开一个 Linux 容器（免费用量约 120 核时/月、15 GB 存储），在容器里运行本系统 Flask 服务，再把 5000 端口转发成公网 HTTPS 地址 `https://<codespace 名>-5000.app.github.dev`，手机用流量即可访问，自己的电脑可以关机。

## 1. 把 Codespaces 配置推到 GitHub 仓库

确认仓库里已有：`.devcontainer/devcontainer.json`、`wsgi.py`、`requirements.txt`、`render.yaml`（可选）、全部源码与 `data/`、`static/`、`templates/`。

## 2. 在 GitHub 配置 Codespaces Secrets（防止密钥进仓库）

GitHub → 右上角头像 → **Settings** → 左侧 **Codespaces** → **New secret**，逐个添加（名字必须完全一致，值从本机 `config.json` 对应字段复制）：

| Secret 名称 | 对应 config.json 字段 |
| --- | --- |
| `CAMPUS_GUIDE_LLM_PROVIDER` | 固定值 `openai` |
| `CAMPUS_GUIDE_LLM_OPENAI_API_KEY` | `llm.openai.api_key` |
| `CAMPUS_GUIDE_VISION_PROVIDER` | 固定值 `baidu` |
| `CAMPUS_GUIDE_VISION_BAIDU_AK` / `CAMPUS_GUIDE_VISION_BAIDU_SK` | `vision.baidu.ak` / `sk` |
| `CAMPUS_GUIDE_VISION_YOUDAO_APP_KEY` / `CAMPUS_GUIDE_VISION_YOUDAO_APP_SECRET` | `vision.youdao.app_key` / `app_secret` |
| `CAMPUS_GUIDE_SPEECH_PROVIDER` | 固定值 `baidu` |
| `CAMPUS_GUIDE_SPEECH_BAIDU_AK` / `CAMPUS_GUIDE_SPEECH_BAIDU_SK` | `speech.baidu.ak` / `sk` |
| `CAMPUS_GUIDE_AMAP_KEY` | `amap.key` |

添加时在 **Repository access** 里选中你的 `campus-guide` 仓库。其余默认值（`llm.openai.base_url` = 智谱、`model` = glm-4-flash、视觉大模型 glm-4.1v-thinking-flash 复用同一密钥）已在 `config.py` 里写好，不必再配。

## 3. 创建并启动 Codespace

1. 打开仓库页面 → 绿色 **Code** 按钮 → **Codespaces** 标签 → **Create codespace on main**。
2. 等待一两分钟，容器创建后会自动执行 `pip install -r requirements.txt`。
3. 左侧文件树出现项目后，打开终端（Ctrl+`），运行：

```bash
CAMPUS_GUIDE_APP_HOST=0.0.0.0 CAMPUS_GUIDE_APP_PORT=5000 python app.py
```

终端应显示 `Running on http://0.0.0.0:5000`。

## 4. 把 5000 端口设为公开

- 编辑器下方切到 **Ports（端口）** 面板，应能看到 5000 端口（`.devcontainer` 已默认设为 Public）；
- 如果显示 Private：右键 5000 → **Port Visibility** → **Public**；
- 复制该行 **Forwarded Address** 的地址（形如 `https://xxxx-5000.app.github.dev`）。

浏览器打开该地址，页面状态栏应显示「AI 在线」与「94 个校园点位」。

## 5. 让二维码/分享链接指向公网地址

`app.py` 的分享地址优先读取 `CAMPUS_GUIDE_APP_BASE_URL`，没设时会用请求地址（`wsgi.py` 的 ProxyFix 已能修正反向代理下的 https 与 host）。为保险起见，可以把自己的 Codespace 地址加成一个 Secret：

- Secret 名：`CAMPUS_GUIDE_APP_BASE_URL`，值：`https://xxxx-5000.app.github.dev`
- 停掉终端里的服务（Ctrl+C）后重新运行第 3 步命令即可。二维码与分享页链接就会指向该地址。

（也可以不改 Secret，直接在终端里 `export CAMPUS_GUIDE_APP_BASE_URL=https://xxxx-5000.app.github.dev` 后再启动。）

## 6. 注意事项

- Codespaces 免费额度每月约 120 核时（2 核机器约 60 小时），不用时在 https://github.com/codespaces 里点 Stop/Delete 停止计费。
- 容器闲置约 30 分钟会自动停止，公网地址随之失效；下次演示前重新打开 Codespace、再运行一次第 3 步命令即可（端口公开设置需要重新确认）。
- 容器停止或重建后，`instance/campus_guide.db` 里的缓存和行程会清空，不影响功能。
- 手机浏览器打开 `*.app.github.dev` 在国内的访问速度视网络情况而定；它给出的是有效 HTTPS 证书，麦克风等能力可正常使用。
