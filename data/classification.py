"""Primary ETF research categories. This is a transparent project taxonomy, not a vendor rating.

One category per product: explicit curated research labels, then asset class (cash,
bonds, commodities), investment geography (cross-border), factor strategies, industry/
theme and broad-market rules. Unmatched products remain 未分类; nothing is guessed.
"""
from __future__ import annotations

import re
import pandas as pd

CATEGORIES = ("宽基ETF", "行业ETF", "主题ETF", "策略ETF", "跨境ETF", "债券ETF", "商品ETF", "货币ETF")
UNKNOWN_CATEGORY = "未分类"

# Representative, independently catalog-verified tickers spanning the eight classes.
# Includes all original 21 codes. These are research examples, not recommendations.
_CURATED_GROUPS = {
    "宽基ETF": {
        "510300.SH": "沪深300ETF", "510500.SH": "中证500ETF", "512100.SH": "中证1000ETF",
        "510050.SH": "上证50ETF", "159915.SZ": "创业板ETF", "588000.SH": "科创50ETF",
        "159949.SZ": "创业板50ETF", "159901.SZ": "深证100ETF", "159592.SZ": "中证A50ETF",
    },
    "行业ETF": {
        "512880.SH": "证券ETF", "512800.SH": "银行ETF", "512010.SH": "医药ETF",
        "512480.SH": "半导体ETF", "515220.SH": "煤炭ETF", "512400.SH": "有色金属ETF",
        "512690.SH": "酒ETF", "159928.SZ": "消费ETF", "512170.SH": "医疗ETF",
        "512200.SH": "房地产ETF", "512660.SH": "军工ETF", "515880.SH": "通信设备ETF",
    },
    "主题ETF": {
        "515030.SH": "新能源汽车ETF", "159819.SZ": "人工智能ETF", "562500.SH": "机器人ETF",
        "159770.SZ": "中证机器人ETF", "516160.SH": "新能源ETF", "516510.SH": "云计算ETF",
        "159869.SZ": "动漫游戏ETF",
    },
    "策略ETF": {
        "510880.SH": "上证红利ETF", "515180.SH": "中证红利ETF", "512890.SH": "红利低波ETF",
        "515450.SH": "大盘红利低波ETF", "510030.SH": "上证180价值ETF", "515910.SH": "中国A股质量ETF",
        "515590.SH": "中证500等权ETF", "561550.SH": "中证500增强策略ETF",
    },
    "跨境ETF": {
        "159941.SZ": "纳斯达克100ETF", "513050.SH": "中概互联网ETF", "513180.SH": "恒生科技ETF",
        "513500.SH": "标普500ETF", "513520.SH": "日经225ETF", "513030.SH": "德国DAXETF",
        "159920.SZ": "恒生ETF", "513090.SH": "香港证券ETF",
    },
    "债券ETF": {
        "511010.SH": "5年期国债ETF", "511260.SH": "10年期国债ETF", "511090.SH": "30年期国债ETF",
        "511520.SH": "政策性金融债ETF", "511380.SH": "可转债ETF", "511220.SH": "城投债ETF",
        "511360.SH": "短融ETF",
    },
    "商品ETF": {
        "518880.SH": "黄金ETF", "159934.SZ": "黄金ETF易方达", "159985.SZ": "豆粕期货ETF",
        "159980.SZ": "有色金属期货ETF", "159981.SZ": "能源化工期货ETF",
    },
    "货币ETF": {
        "511880.SH": "银华日利", "511990.SH": "华宝添益", "511660.SH": "建信现金添益",
        "511700.SH": "平安货币ETF", "511850.SH": "招商财富宝", "159001.SZ": "易方达保证金ETF",
    },
}
DEFAULT_ETFS = {code: name for group in _CURATED_GROUPS.values() for code, name in group.items()}
CURATED_CATEGORIES = {code: category for category, group in _CURATED_GROUPS.items() for code in group}


def _text(row, *keys: str) -> str:
    return " ".join(str(row[k]).strip() for k in keys if k in row and pd.notna(row[k])).upper()


def classify_etf(row) -> tuple[str, str]:
    """Return (primary category, evidence label); never classify a generic stock ETF as broad by default."""
    symbol = _text(row, "symbol", "ts_code")
    if symbol in CURATED_CATEGORIES:
        return CURATED_CATEGORIES[symbol], "curated"
    # Names/index names identify the underlying investment; vendor style/type provides coarse context.
    names = _text(row, "name", "full_name", "exchange_name", "index_name", "csname", "cname", "extname")
    types = _text(row, "fund_type", "invest_type", "fund_style", "etf_type", "type")
    joined = names + " " + types
    if re.search(r"货币|保证金(?:收益|快线|ETF)|现金管理|现金添益|银华日利|华宝添益", joined):
        return "货币ETF", "metadata:cash"
    if re.search(r"债券|债基|国债|中债|政金债|信用债|可转债|可交换债|城投债|公司债|金融债|利率债|短融|地方债|同业存单|中期票据", joined):
        return "债券ETF", "metadata:bond"
    # Gold miners and gold-industry equities are not physical gold; distinguish the exposure.
    if re.search(r"商品期货|大宗商品|黄金现货|上海金|豆粕|商品型|有色金属期货|能源化工期货|农产品期货|白银期货", joined) or (
        re.search(r"黄金(?:ETF|交易型|9999|99\.99|指数|现货)", names) and not re.search(r"黄金股|黄金产业|黄金矿|金矿", names)
    ):
        return "商品ETF", "metadata:commodity"
    if re.search(r"QDII|港股|香港|恒生|纳斯达克|纳指|日经|美国|道琼斯|德国|法国|欧洲|越南|印度|韩国|沙特|巴西|海外|中概|全球|亚太|东南亚|DAX|S&P\s*500|标普(?:500|100|1000)", joined):
        return "跨境ETF", "metadata:geography"
    if re.search(r"红利|股息|低波|价值|基本面|等权|质量|增强|多因子|SMART\s*BETA|高分红|动量|成长(?:策略|因子|ETF|指数)|股债平衡|ESG|量化", joined):
        return "策略ETF", "metadata:factor"
    if re.search(r"主题|人工智能|机器人|新能源|碳中和|储能|光伏|智能(?:汽车|制造|电网)|数字经济|云计算|大数据|新材料|创新药|卫星|低空经济|物联网|专精特新|一带一路|养老|长三角|绿色|环保|5G|锂电|电池|稀土|动漫游戏|软件|互联网|科技(?:创新|产业|龙头)", names):
        return "主题ETF", "metadata:theme"
    if re.search(r"银行|证券|券商|保险|医疗|医药|中药|食品|饮料|白酒|酒ETF|消费|半导体|芯片|通信|电信|军工|煤炭|钢铁|有色|房地产|建材|化工|石油|石化|家电|旅游|农业|传媒|电力|公用事业|金融|运输|建筑|汽车|纺织|机械|计算机|电子|黄金股", names):
        return "行业ETF", "metadata:industry"
    if re.search(r"沪深300|中证(?:A50|A100|A500|100|200|500|800|1000|2000|全指|全市场)|上证(?:50|180|380|综指)|深证(?:50|100|300|成指)|创业板(?:50|100|指数|ETF)|科创(?:板?50|100|200|综指|创业50)|科创创业|北证50|MSCI中国A股|全市场", names):
        return "宽基ETF", "metadata:broad"
    return UNKNOWN_CATEGORY, "unclassified"


def classify_metadata(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    if out.empty:
        out["category"] = pd.Series(dtype="string")
        out["category_source"] = pd.Series(dtype="string")
        return out
    classified = out.apply(classify_etf, axis=1, result_type="expand")
    out["category"] = classified[0].astype("string")
    out["category_source"] = classified[1].astype("string")
    return out
