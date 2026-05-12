# 小雅平台文档爬虫

从南开大学小雅在线教学平台（`nankai.ai-augmented.com`）下载课件文档。平台不提供下载按钮，本工具通过 Playwright 浏览器自动化逐页截图 OW365 文档查看器中的 SVG 幻灯片，再合并为 PDF。

## 安装

```bash
# 创建独立 conda 环境（推荐）
conda create -n xiaoya python=3.12
conda activate xiaoya

# 安装依赖
pip install -r requirements.txt

# 安装 Playwright 浏览器
playwright install chromium
```

## 配置

复制 `config.example.json` 为 `config.json`，填写以下字段：

| 字段 | 说明 |
|------|------|
| `cookie` | 从浏览器 F12 → Network → 复制完整 Cookie 字符串 |
| `course_url` | 文档页面的完整 URL（地址栏直接复制） |
| `method` | `auto`（默认，先尝试 API 再截图）、`api`、`browser` |
| `output_dir` | 输出目录，默认 `./output` |
| `browser.headless` | `true` 无头模式，`false` 可看到浏览器操作过程 |

Cookie 中的关键字段是 `NK-prd-access-token`，程序用它作为 Bearer token 进行 API 认证。

## 使用

```bash
# 下载指定文档
python -m crawler.main -c config.json

# 列出课程资源（不下载）
python -m crawler.main -c config.json --list

# 只下载名称包含关键词的文档
python -m crawler.main -c config.json --doc "第9周"

# 强制使用浏览器截图模式
python -m crawler.main -c config.json -m browser

# 调试模式（显示浏览器窗口 + 详细日志）
python -m crawler.main -c config.json -m browser -v
```

## 工作原理

1. 加载配置并验证 Cookie 有效性
2. 打开文档预览页面，等待 SPA 渲染
3. 自动点击"确定"确认对话框
4. 检测 OW365 iframe，解析幻灯片总数（如"共 93 张"）
5. 逐页截图 iframe 内的 SVG 幻灯片元素
6. 将所有截图合并为单个 PDF，以文档标题命名

## 项目结构

```
xiaoya/
├── config.json          # 运行时配置
├── config.example.json  # 配置模板
├── requirements.txt     # Python 依赖
├── reference/PRD.md     # 产品需求文档
└── crawler/             # 核心代码
    ├── config.py        # 常量与配置加载
    ├── auth.py          # Cookie + token 认证
    ├── api.py           # API 调用（资源列表、URL 签名）
    ├── downloader.py    # HTTP 文件下载
    ├── renderer.py      # Playwright 浏览器截图
    ├── converter.py     # 图片 → PDF 合并
    ├── utils.py         # 工具函数
    └── main.py          # CLI 入口
```
