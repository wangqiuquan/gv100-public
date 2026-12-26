import type { SnapshotData } from '../types';
import { fmtDateTime } from '../format';

interface Props {
  meta: SnapshotData['meta'];
}

const SOURCE_LABELS: Record<string, string> = {
  cnindex_official: '国证/中证指数官网',
  eastmoney_push2his: '东方财富公开行情（后复权）',
  tencent_fqkline: '腾讯公开行情（后复权回退）',
  yahoo_finance: 'Yahoo Finance 公开行情',
};

export function DisclaimerFooter({ meta }: Props) {
  const sources = meta.sources || [];
  const usedTencent = sources.includes('tencent_fqkline');
  const sourceSummary = sources.length
    ? sources.map((s) => SOURCE_LABELS[s] || s).join(' · ')
    : '国证/中证指数官网 · 公开行情源 · Yahoo Finance';
  const cnBasisDesc = usedTencent
    ? '腾讯公开后复权日线（东方财富不可用时自动回退）'
    : '东方财富公开后复权日线';

  return (
  <footer className="footer">
      <details>
        <summary>计算规则与数据口径说明（点击展开）</summary>
        <ul>
          <li><strong>R3 25日回归动量（周检）</strong>：取近 25 个交易日收盘价的自然对数做线性回归，得分 = (exp(斜率 × 252) − 1) × R²。每周最后一个交易日收盘后比较成长与价值得分，持有得分更高且为正的一方；若双方得分均为负，则切换至价值100防守。</li>
          <li><strong>默认实盘口径</strong>：首屏默认以场内可交易 ETF（159259 成长ETF易方达 / 159263 价值ETF易方达，当前快照源：{cnBasisDesc}）计算信号；顶部内嵌官方全收益指数（480080 / 480081）信号作为补充参考，方便及时发现折溢价/跟踪误差导致的分歧。</li>
          <li><strong>50/50 定期再平衡</strong>：月度（每月末）与季度（每季末）最后一个交易日收盘检查，次日开盘恢复 50% / 50% 等权配置；回测按单边 8 bps 交易成本扣除。</li>
          <li><strong>实盘精选 7 只组合</strong>：按公开规则严格因果复算，回测默认按单边 4 bps 交易成本扣除（其中 V3_3 采用东方财富公开 513100 净值做 T-2 因果去溢价；跨市场组合使用 Yahoo Finance 公开复权日线，美元计价未折算汇率，与本地人民币账户口径略有差异）。</li>
        </ul>
      </details>
      <div className="footer-meta-line tabular">
        <span>数据来源：{sourceSummary}</span>
        <span>·</span>
        <span>规则版本 {meta.signal_rule_version}</span>
        <span>·</span>
        <span>最后更新：{fmtDateTime(meta.generated_at)}</span>
      </div>
      <p className="footer-disclaimer">
        免责声明：本页面为公开历史数据研究与模拟信号展示站点，不接收或托管任何投资本金，历史回测与模拟收益不代表未来表现，不构成投资建议。自动实盘交易当前未启用。
      </p>
    </footer>
  );
}
