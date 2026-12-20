# 成长100 × 价值100 · 公网轮动看板

完全独立、零服务器成本、手机/电脑浏览器直接打开的纯静态网页应用。

- **主看板（默认场内 ETF 实盘口径 `159259` / `159263`）**：
  - `R3_REGRESS_MOM`（25日对数回归斜率 × R² 周检轮动，双负切价值100防守）实时持仓、得分差值与切换历史。
  - 顶部内嵌「全收益指数 `480080` / `480081` 补充参考」状态条（直观提示场内与指数信号是否一致或存在分歧），并支持一键切换查看 14 年全收益指数视角。
  - `50/50` 月度 / 季度再平衡漂移监控 + 纯前端本地 100 股整数手仓位试算器。
  - 成长/价值比值分位、252 日滚动相关性、场内 ETF 相对全收益指数跟踪误差监控。
- **实盘精选看板（7 只组合）**：
  - `V3_3`（T-2 去溢价两层轮动）、`M5_1`（两层宏观行业轮动）、`B2_6`（纯 A 股五资产双周期）、`B2_5`（200 日趋势控波双引擎）、`B2_4`（全球六大类无杠杆宏观）、`PAA`（半数下跌避险）、`REF25`（四大类 25 日强势轮动）。

> 本项目仅依赖公开免费行情接口（国证/中证官网、东方财富公开接口、Yahoo Finance），**不依赖同花顺登录、不需要任何私有凭证、不依赖家里电脑开机**。

---

## 本地开发与构建

```bash
# 1. 拉取最新公开数据并生成快照
python -m pip install -r scripts/requirements.txt
python scripts/update_snapshot.py

# 2. 运行因果与容错测试
pytest tests/test_snapshot.py -q

# 3. 安装依赖并构建静态网站
npm install
npm run build
npm run preview
```

---

## 3 分钟部署到公网（方案 A：Cloudflare Pages / 腾讯云 EdgeOne Pages）

> 务必新建一个**独立公开仓库**（例如 `gv100-public`），仅上传本目录的内容，切勿把主项目 `.env` 或私有研究目录一并推送。

```bash
# 仅复制本目录到新目录并推送到独立 GitHub 仓库
git init
git add .
git commit -m "feat: initial gv100 public dashboard"
git branch -M main
git remote add origin https://github.com/<你的用户名>/gv100-public.git
git push -u origin main
```

### 选择托管平台（任选其一，均免费）

1. **腾讯云 EdgeOne Pages（推荐 · 国内手机访问最稳）**
   - 登录腾讯云 EdgeOne Pages → 「创建项目」→ 连接 GitHub 仓库 `gv100-public`。
   - 构建命令：`npm run build`；输出目录：`dist`；Node 版本：`20` 或 `22`。
   - 部署完成后即可获得公开 HTTPS 链接（绑定个人域名效果更佳）。
2. **Cloudflare Pages（全球 CDN 极快、稳定免费）**
   - 登录 Cloudflare Dashboard → **Workers & Pages** → **Create** → **Pages** → **Connect to Git** 选择 `gv100-public`。
   - Framework preset：`Vite`；Build command：`npm run build`；Build output directory：`dist`。
3. **自动每日更新**
   - 进入 GitHub 仓库 → **Settings → Actions → General**，确认 **Workflow permissions** 已选为 **Read and write permissions**。
   - `.github/workflows/daily-update.yml` 会在每个交易日北京时间 **16:15 / 18:00**（A 股收盘后）以及 **08:35**（美股收盘后）自动拉数、质检、更新 `public/data/gv100-snapshot.json` 并触发托管平台自动重新发布（约 30 秒生效）。

---

## 免责声明

本看板仅基于公开历史行情与透明数学规则展示研究回测与模拟信号，**不接收或托管任何资金，不构成任何投资建议或收益承诺**。市场有风险，投资需谨慎。
