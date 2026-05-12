# 小雅平台 PDF/PPTX 文档爬虫 — 产品需求文档 (PRD)

> **实现状态（2026-05-12）**：核心功能已实现并验证。浏览器截图方案（方案 B）为主要工作模式，
> OW365 iframe 内 SVG 逐页截图 + img2pdf 合并 PDF。API 直接下载（方案 A）因平台 API 未公开而
> 作为可选降级路径保留。

## 1. 背景与目标

### 1.1 背景

南开大学小雅教学平台（`nankai.ai-augmented.com`）上的课件（PDF/PPTX）以在线预览方式展示，**不提供直接下载按钮**。平台通过阿里云 OSS 存储文件，并使用 `seeSignUrl` API 对文件 URL 进行签名，前端通过 JavaScript 将文档渲染为图片/Canvas 进行展示。

用户需要将这些课件内容保存到本地，用于离线学习。

### 1.2 目标

编写一个爬虫程序，能够：
1. 自动登录小雅平台（或复用浏览器 Cookie）
2. 遍历指定课程的所有文档资源
3. 提取文档的原始文件 URL 或逐页截图
4. 将文档内容保存为本地可用格式（PDF / 图片）

### 1.3 非目标

- 不涉及视频课程的爬取
- 不做批量课程的全站爬取
- 不破解平台的 DRM 或付费墙机制

---

## 2. 平台技术分析

### 2.1 已知技术栈

| 组件 | 技术 |
|------|------|
| 前端框架 | Vue/React SPA（`/app/jx-web/js/index-DnVghlCR.js`） |
| 文件存储 | 阿里云 OSS（`aia-publication.oss-cn-shanghai.aliyuncs.com`） |
| 文件签名 | `seeSignUrl` API（`/api/jw-starcmooc/oss/seeSignUrl`） |
| 文档渲染 | OW365（Office Web 365）via WOPI 协议，SVG 逐页渲染 |
| 视频播放 | AliPlayer 2.9.12 |
| 数据加密 | CryptoJS |

### 2.2 文档预览流程（已验证）

```
用户请求页面
  → 前端 SPA 加载（#root 渲染，约 2-3s）
    → 弹出"是否确认打开文件"对话框 → 用户点"确定"
      → 加载 OW365 iframe（x1.ow365.cn，WOPI 协议）
        → iframe 内渲染 SVG 幻灯片（1184×666 px）
          → 导航栏显示"第 X 张幻灯片，共 N 张"
            → 点击翻页按钮或 ArrowRight 切换幻灯片
```

### 2.3 关键 URL 模式

```
# OSS 文件地址
https://aia-publication.oss-cn-shanghai.aliyuncs.com/oss-nankai/jw/{file_id}.pdf

# 签名接口
https://nankai.ai-augmented.com/api/jw-starcmooc/oss/seeSignUrl?url={oss_url}

# 课程资源 API（待确认）
https://nankai.ai-augmented.com/api/jw-starcmooc/resource/{course_id}/list
```

---

## 3. 方案设计

### 3.1 方案对比

| 方案 | 原理 | 优点 | 缺点 |
|------|------|------|------|
| **A: API 直接下载** | 逆向 seeSignUrl 接口，获取签名后直接下载原文件 | 最快、质量最高、保留原始格式 | 需要逆向 API，可能有反爬 |
| **B: Selenium 截图** | 用浏览器自动化逐页滚动并截图 | 不需要逆向，行为接近真实用户 | 速度慢、图片质量受限于屏幕分辨率 |
| **C: Puppeteer/Playwright** | 无头浏览器拦截网络请求，抓取文档图片资源 | 可拦截渲染用的图片 URL | 需要分析渲染逻辑 |

**推荐方案：A 为主，B/C 为备选。** 先尝试 API 直接下载，如果遇到反爬则降级为浏览器自动化。

---

## 4. 详细实现设计

### 4.1 技术选型

| 需求 | 工具 |
|------|------|
| HTTP 请求 | Python `requests` + `session` |
| 浏览器自动化（备选） | `playwright` 或 `selenium` |
| PDF 合并 | `PyPDF2` / `img2pdf` |
| 图片处理 | `Pillow` |
| CLI 参数 | `argparse` |
| 配置管理 | `.env` / `config.json` |

### 4.2 项目结构

```
xiaoya/
├── config.json              # 运行时配置（Cookie、课程URL等）
├── config.example.json      # 配置模板（含中文注释）
├── requirements.txt         # Python 依赖
├── reference/
│   └── PRD.md               # 本文档
├── output/                  # 下载输出目录
└── crawler/                 # 核心代码包
    ├── __init__.py
    ├── config.py            # 常量 + load_config()
    ├── auth.py              # AuthManager — Cookie + Bearer token 认证
    ├── api.py               # XiaoyaAPI — 资源列表 + seeSignUrl 签名
    ├── downloader.py        # DocumentDownloader — 流式下载 + 并发
    ├── renderer.py          # PageRenderer — Playwright + OW365 iframe 截图
    ├── converter.py         # DocumentConverter — 图片 → PDF
    ├── utils.py             # ensure_dir / sanitize_filename / retry
    └── main.py              # CLI 入口 + 管道编排
```

### 4.3 模块设计

#### 4.3.1 认证模块 (`auth.py`)

```python
class AuthManager:
    """管理小雅平台的认证状态"""

    def __init__(self, cookie_str: str = None, cookie_file: str = None):
        """
        支持两种认证方式：
        1. 直接传入 Cookie 字符串
        2. 从文件读取 Cookie
        """

    def get_session(self) -> requests.Session:
        """返回带有认证信息的 Session 对象"""

    def validate(self) -> bool:
        """验证 Cookie 是否有效"""
```

**Cookie 获取方式：**
1. 用户在浏览器中登录小雅平台
2. 通过 F12 开发者工具 → Network → 复制请求头中的 Cookie
3. 将 Cookie 保存到 `config.json`

#### 4.3.2 API 模块 (`api.py`)

```python
class XiaoyaAPI:
    """小雅平台 API 封装"""

    BASE_URL = "https://nankai.ai-augmented.com"

    def get_course_resources(self, course_id: str) -> list:
        """获取课程资源列表"""

    def get_signed_url(self, oss_url: str) -> str:
        """通过 seeSignUrl 获取签名后的可访问 URL"""

    def get_document_pages(self, doc_url: str) -> list:
        """获取文档的逐页图片 URL 列表（如果平台提供）"""
```

#### 4.3.3 下载模块 (`downloader.py`)

```python
class DocumentDownloader:
    """文档下载器"""

    def download_pdf(self, signed_url: str, output_path: str) -> str:
        """直接下载 PDF 文件"""

    def download_pptx(self, signed_url: str, output_path: str) -> str:
        """直接下载 PPTX 文件"""

    def download_page_images(self, page_urls: list, output_dir: str) -> list:
        """下载文档的逐页图片"""

    def batch_download(self, resource_list: list, output_dir: str) -> dict:
        """批量下载课程资源"""
```

#### 4.3.4 浏览器截图模块 (`renderer.py`) — 备选方案

```python
class BrowserRenderer:
    """使用 Playwright 进行浏览器自动化截图"""

    def __init__(self, headless: bool = True):
        """
        初始化浏览器实例
        支持注入 Cookie 复用登录态
        """

    def render_document(self, page_url: str, output_dir: str) -> list:
        """
        打开文档预览页面
        逐页滚动并截图
        返回截图文件路径列表
        """

    def scroll_and_capture(self, page, total_pages: int) -> list:
        """
        模拟翻页操作
        每翻一页等待渲染完成
        截取文档区域（排除工具栏等UI元素）
        """
```

#### 4.3.5 转换模块 (`converter.py`)

```python
class DocumentConverter:
    """将图片序列合并为 PDF"""

    def images_to_pdf(self, image_paths: list, output_path: str) -> str:
        """将多张图片合并为单个 PDF"""

    def optimize_images(self, image_dir: str) -> list:
        """优化图片质量/大小"""
```

### 4.4 执行流程

```
┌─────────────────────────────────────────────────┐
│ 1. 初始化                                        │
│    读取 config.json → 创建 Session → 验证 Cookie  │
└──────────────────────┬──────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────┐
│ 2. 获取课程资源列表                               │
│    GET /api/resource/{course_id}/list             │
│    → 解析出文档类型的资源（PDF/PPTX）               │
└──────────────────────┬──────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────┐
│ 3. 逐个处理文档                                   │
│    对每个文档：                                    │
│    3a. 调用 seeSignUrl 获取签名 URL                │
│    3b. 尝试直接下载（方案 A）                       │
│    3c. 若失败，降级为浏览器截图（方案 B）            │
└──────────────────────┬──────────────────────────┘
                       ▼
┌─────────────────────────────────────────────────┐
│ 4. 后处理                                        │
│    图片 → PDF 合并                                │
│    按课程/周次组织目录结构                          │
│    生成下载报告                                    │
└─────────────────────────────────────────────────┘
```

### 4.5 配置文件格式 (`config.json`)

```json
{
    "cookie": "从浏览器复制的完整Cookie字符串",
    "course_url": "https://nankai.ai-augmented.com/app/jx-web/mycourse/{groupId}/resource/{resourceId}/{documentId}",
    "output_dir": "./output",
    "method": "auto",
    "browser": {
        "headless": true,
        "viewport_width": 1920,
        "viewport_height": 1080,
        "wait_after_scroll_ms": 2000
    },
    "download": {
        "concurrency": 3,
        "retry": 3,
        "timeout": 30
    }
}
```

### 4.6 输出目录结构

```
output/
├── 软件工程_2026春/
│   ├── 第9周_软件编程实现/
│   │   ├── page_001.png
│   │   ├── page_002.png
│   │   ├── ...
│   │   └── 第9周_软件编程实现.pdf
│   ├── 第10周_xxx/
│   │   └── ...
│   └── download_report.json
```

---

## 5. 使用说明

### 5.1 安装依赖

```bash
pip install requests pillow img2pdf playwright
playwright install chromium
```

### 5.2 获取 Cookie

1. 用浏览器打开 `https://nankai.ai-augmented.com` 并登录
2. 按 F12 打开开发者工具
3. 切换到 Network 标签页
4. 随便点击一个请求，复制 Request Headers 中的 `Cookie` 值
5. 粘贴到 `config.json` 的 `cookie` 字段

### 5.3 运行

```bash
# 下载指定课程的所有文档
python main.py --config config.json

# 只下载特定文档
python main.py --config config.json --doc "第9周_软件编程实现"

# 强制使用浏览器截图模式
python main.py --config config.json --method browser
```

---

## 6. 反爬与风险应对

| 风险 | 应对策略 |
|------|---------|
| Cookie 过期 | 程序检测 401/403 后提示用户重新获取 |
| 接口限流 | 添加随机延迟（1-3s），控制并发数 |
| seeSignUrl 签名变化 | 每次请求重新获取签名，不缓存 |
| 验证码 | 降级为手动模式，弹出浏览器让用户操作 |
| 文档转为纯 Canvas 渲染 | 使用 Playwright 截图，无法直接下载原文件 |
| IP 封禁 | 支持配置代理 |

---

## 7. 里程碑

| 阶段 | 内容 | 预计时间 |
|------|------|---------|
| M1 | 逆向分析 API，确认 seeSignUrl 接口参数 | 1-2 天 |
| M2 | 实现方案 A（API 直接下载） | 1 天 |
| M3 | 实现方案 B（浏览器截图）作为备选 | 1 天 |
| M4 | 批量下载 + 图片转 PDF | 0.5 天 |
| M5 | 测试 + 异常处理 + 文档 | 0.5 天 |

---

## 8. 待确认事项

1. ~~**课程资源 API 的具体路径和参数**~~ — **已确认**：平台使用 SPA 前端，资源列表 API 未公开文档；当前通过 URL 中的 groupId/resourceId/documentId 直接定位文档
2. **seeSignUrl 是否需要额外的请求参数**（如 token、timestamp）— 当前实现仅传 `url` 参数，配合 Bearer token 认证即可工作
3. ~~**文档渲染方式**~~ — **已确认**：OW365（Office Web 365）通过 WOPI 协议在 cross-origin iframe 中渲染 SVG 幻灯片，每页 1184×666 px
4. ~~**是否需要登录才能访问文档**~~ — **已确认**：需要有效 Cookie（`NK-prd-access-token` 作为 Bearer token）
5. ~~**单个文档的页数上限**~~ — **已验证**：实测 93 页 PPTX 可正常逐页截图，无明显上限
