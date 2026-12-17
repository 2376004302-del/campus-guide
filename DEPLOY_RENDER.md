# 部署到 Render（电脑不在身边时手机也能访问）

> Render 的 **Static Site**（如 `ziliqianqiu.onrender.com/login.html` 这类纯静态页面）只能托管 HTML/CSS/JS，不能运行本系统的 Flask 后端。
> 本系统需要创建 **Web Service**（Python 运行环境），或直接使用仓库里的 `render.yaml` 蓝图。

## 1. 把代码推到 GitHub

Render 通过 Git 仓库部署，先在 GitHub 建一个空仓库（Public / Private 均可），在本目录执行：

```bat
git init
git add .
git commit -m "校园智游：智慧校园导览与研学路线规划系统"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
```

`.gitignore` 已忽略 `config.json`、`instance/`、`__pycache__/` 等，**密钥不会进入仓库**；`config_offline.json` 不含任何密钥，可以提交。

## 2. 在 Render 创建 Web Service

推荐用蓝图：Render 控制台 → **New → Blueprint** → 选择刚才的仓库 → Render 自动读取根目录的 `render.yaml`。

也可以手动 **New → Web Service**，填写：

| 项目 | 值 |
| --- | --- |
| Runtime | Python |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `gunicorn --bind 0.0.0.0:$PORT --workers 1 --threads 4 --timeout 120 wsgi:app` |
| Instance Type | Free |
| 环境变量 `PYTHON_VERSION` | `3.11.9` |

## 3. 填写环境变量（密钥）

`render.yaml` 中标记了 `sync: false` 的变量需要你在 Render 控制台 Environment 里填写，值来自本机 `config.json`：

| Render 环境变量 | 对应 config.json 字段 |
| --- | --- |
| `CAMPUS_GUIDE_LLM_OPENAI_API_KEY` | `llm.openai.api_key` |
| `CAMPUS_GUIDE_VISION_BAIDU_AK` / `_SK` | `vision.baidu.ak` / `sk` |
| `CAMPUS_GUIDE_VISION_YOUDAO_APP_KEY` / `_APP_SECRET` | `vision.youdao.app_key` / `app_secret` |
| `CAMPUS_GUIDE_SPEECH_BAIDU_AK` / `_SK` | `speech.baidu.ak` / `sk` |
| `CAMPUS_GUIDE_AMAP_KEY` | `amap.key` |

`config.py` 支持 `CAMPUS_GUIDE_` 前缀的环境变量覆盖嵌套字段（下划线连接），已用模拟环境验证过上述变量名都能正确生效；视觉大模型 `glm-4.1v-thinking-flash` 会自动复用 `llm.openai` 的密钥。

## 4. 绑定公网地址

部署完成后 Render 会给一个地址，形如 `https://<服务名>.onrender.com`：

1. 打开该地址确认首页状态栏显示「AI 在线」与「94 个校园点位」；
2. 回到 Render → Environment，把 `CAMPUS_GUIDE_APP_BASE_URL` 改成实际地址（例如 `https://campus-guide-xxxx.onrender.com`），保存后自动重新部署；
3. 之后手机任意网络直接访问该地址，二维码与分享链接也会指向它。

## 5. 免费实例注意事项

- Free 实例约 15 分钟无访问会自动休眠，下一次打开需要 30–60 秒冷启动，页面等待即可；演示前可先访问一次唤醒。
- 磁盘是临时的，重启/重新部署后 `instance/campus_guide.db`（SQLite 缓存与行程）会清空，不影响功能（会自动重建缓存）。
- 内存 512 MB：沿道路路网（downscale=2）加载约 1.2 秒，正常访问没有问题。
- 拍照识别在线上需要视觉大模型兜底时约 10–13 秒，`gunicorn --timeout 120` 已留足时间。
- 公网地址无登录鉴权，任何人拿到链接都能调用接口并消耗你的 API 额度，假期/演示结束后可在 Render 把服务 Suspend。
- Render 控制台在国内可能需要可用的网络环境；部署完成后手机访问 `*.onrender.com` 的体验与你给的 `ziliqianqiu.onrender.com` 相同。
