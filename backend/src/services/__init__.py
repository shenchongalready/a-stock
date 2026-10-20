"""所有业务服务模块。

按职能拆分：
    account_trade_import_service 账户级文件导入/重复检测/确认/撤销
    market_data_service       Tushare 股票/行情同步
    fundamental_service       三大报表 + 缓存过期判断
    news_service              5 个新闻 Provider + 实体识别
    llm_service               LLM 中转 + ModelRouter + 审计
    notification_service      5 通道通知 + 重试 + 审计
    report_service            报告 Markdown/HTML + 状态流转
    scheduler_service         自研任务调度 + job_runs 审计
    analytics_service         风险评分 / 组合归因 / 复盘统计
    technical_service         MA/EMA/MACD/RSI/布林带 + 信号
    backtest_service          ma_cross / rsi 简易回测
    instrument_service        ETF / 可转债 / 港股 / 美股 元数据
    backup_service            PostgreSQL/运行数据备份与表 CSV 导出
    recommendation_service    系统建议追踪 + 真实表现
    auth_service              API Token（可选启用）
"""
