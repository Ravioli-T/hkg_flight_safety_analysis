"""
机场天气数据采集器
采集目标机场的历史天气和预报数据
数据源：Open-Meteo API（免费，无需API Key）
API文档：https://open-meteo.com/en/docs
"""
import os
import sys
import time
import argparse
import logging
from datetime import datetime, timedelta
from typing import Dict, Optional
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
try:
    from tqdm import tqdm
    HAS_TQDM = True
except ImportError:
    HAS_TQDM = False

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# API配置
HISTORICAL_API_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_API_URL = "https://api.open-meteo.com/v1/forecast"

# 机场配置（与01和02中的机场对应）
AIRPORTS = {
    "HKG": {"lat": 22.3080, "lon": 113.9185, "name": "Hong Kong International", "timezone": "Asia/Hong_Kong"},
    "NRT": {"lat": 35.7647, "lon": 140.3864, "name": "Tokyo Narita", "timezone": "Asia/Tokyo"},
    "HND": {"lat": 35.5494, "lon": 139.7798, "name": "Tokyo Haneda", "timezone": "Asia/Tokyo"},
    "KIX": {"lat": 34.4347, "lon": 135.2441, "name": "Osaka Kansai", "timezone": "Asia/Tokyo"},
    "CTS": {"lat": 42.7752, "lon": 141.6924, "name": "Sapporo New Chitose", "timezone": "Asia/Tokyo"},
    "OKA": {"lat": 26.1958, "lon": 127.6459, "name": "Okinawa Naha", "timezone": "Asia/Tokyo"},
    "FUK": {"lat": 33.5859, "lon": 130.4511, "name": "Fukuoka", "timezone": "Asia/Tokyo"}
}

# 需要采集的天气变量
HOURLY_VARIABLES = [
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "weather_code",
    "wind_speed_10m",
    "wind_gusts_10m",
    "visibility",
    "cloud_cover"
]

# 数据输出目录
OUTPUT_DIR = "data/raw"
LOG_DIR = "logs"

# 请求间隔（秒）
REQUEST_DELAY = 0.5

# 采集日期范围：默认从今天起往前91天（与01保持一致）
# 注意：历史API通常不支持"今天"作为结束日期，使用"昨天"作为默认结束日期
_today = datetime.now()
_yesterday = _today - timedelta(days=1)
_start_date = _yesterday - timedelta(days=90)  # 昨天往前90天，总共91天
START_DATE = _start_date.strftime("%Y-%m-%d")
END_DATE = _yesterday.strftime("%Y-%m-%d")


def setup_logging() -> logging.Logger:
    """
    配置日志系统
    """
    if not os.path.exists(LOG_DIR):
        os.makedirs(LOG_DIR)
    
    log_file = os.path.join(LOG_DIR, "weather_collection.log")
    
    # 配置日志格式
    log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'
    
    # 创建logger
    logger = logging.getLogger("openmeteo_collector")
    logger.setLevel(logging.INFO)
    
    # 避免重复添加handler
    if not logger.handlers:
        # 文件handler
        file_handler = logging.FileHandler(log_file, encoding='utf-8')
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(logging.Formatter(log_format, date_format))
        
        # 控制台handler
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(logging.Formatter(log_format, date_format))
        
        logger.addHandler(file_handler)
        logger.addHandler(console_handler)
    
    return logger


def create_session() -> requests.Session:
    """
    创建带重试机制的requests会话
    """
    session = requests.Session()
    
    # 设置重试策略
    retry_strategy = Retry(
        total=3,
        backoff_factor=2,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"]
    )
    
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    
    # 设置请求头
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'application/json',
        'Accept-Language': 'en-US,en;q=0.9',
    })
    
    return session


def fetch_historical_weather(
    airport_code: str,
    start_date: str,
    end_date: str,
    session: requests.Session,
    logger: logging.Logger
) -> pd.DataFrame:
    """
    调用历史数据API获取指定日期范围的天气数据
    
    参数:
        airport_code: 机场代码
        start_date: 开始日期，格式 "YYYY-MM-DD"
        end_date: 结束日期，格式 "YYYY-MM-DD"（历史API通常不支持"今天"，建议使用"昨天"或更早）
        session: requests会话对象
        logger: 日志记录器
    
    返回:
        DataFrame，包含机场代码、机场名称、日期时间和所有天气变量
    """
    if airport_code not in AIRPORTS:
        logger.error(f"未知机场代码: {airport_code}")
        return pd.DataFrame()
    
    # 验证日期范围：历史API通常不支持"今天"作为结束日期
    try:
        end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        today_dt = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        
        # 如果结束日期是今天或未来，调整为昨天
        if end_dt >= today_dt:
            end_dt = today_dt - timedelta(days=1)
            end_date = end_dt.strftime("%Y-%m-%d")
            logger.warning(f"{airport_code}: 结束日期调整为昨天 ({end_date})，历史API不支持今天作为结束日期")
        
        # 验证开始日期不晚于结束日期
        start_dt = datetime.strptime(start_date, "%Y-%m-%d")
        if start_dt > end_dt:
            logger.error(f"{airport_code}: 开始日期 ({start_date}) 不能晚于结束日期 ({end_date})")
            return pd.DataFrame()
    except ValueError as e:
        logger.error(f"{airport_code}: 日期格式错误 - {str(e)}")
        return pd.DataFrame()
    
    airport_info = AIRPORTS[airport_code]
    lat = airport_info["lat"]
    lon = airport_info["lon"]
    airport_name = airport_info["name"]
    timezone = airport_info["timezone"]
    
    # 构建API请求参数
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": start_date,
        "end_date": end_date,
        "hourly": ",".join(HOURLY_VARIABLES),
        "timezone": timezone
    }
    
    try:
        logger.info(f"正在获取 {airport_code} ({airport_name}) 的历史天气数据: {start_date} 至 {end_date}")
        logger.debug(f"API URL: {HISTORICAL_API_URL}")
        logger.debug(f"请求参数: {params}")
        
        # 发送请求
        response = session.get(HISTORICAL_API_URL, params=params, timeout=30)
        
        if response.status_code != 200:
            logger.error(f"{airport_code}: HTTP {response.status_code} - {response.text[:200]}")
            return pd.DataFrame()
        
        data = response.json()
        
        # 检查是否有数据
        if "hourly" not in data:
            logger.warning(f"{airport_code}: API返回数据中没有hourly字段")
            return pd.DataFrame()
        
        hourly_data = data["hourly"]
        
        if not hourly_data or "time" not in hourly_data:
            logger.warning(f"{airport_code}: 没有时间数据")
            return pd.DataFrame()
        
        # 构建DataFrame
        df = pd.DataFrame({
            "datetime": pd.to_datetime(hourly_data["time"]),
            "temperature_2m": hourly_data.get("temperature_2m", [None] * len(hourly_data["time"])),
            "relative_humidity_2m": hourly_data.get("relative_humidity_2m", [None] * len(hourly_data["time"])),
            "precipitation": hourly_data.get("precipitation", [None] * len(hourly_data["time"])),
            "weather_code": hourly_data.get("weather_code", [None] * len(hourly_data["time"])),
            "wind_speed_10m": hourly_data.get("wind_speed_10m", [None] * len(hourly_data["time"])),
            "wind_gusts_10m": hourly_data.get("wind_gusts_10m", [None] * len(hourly_data["time"])),
            "visibility": hourly_data.get("visibility", [None] * len(hourly_data["time"])),
            "cloud_cover": hourly_data.get("cloud_cover", [None] * len(hourly_data["time"]))
        })
        
        # 添加机场信息
        df["airport_code"] = airport_code
        df["airport_name"] = airport_name
        
        # 重新排列列顺序
        cols = ["airport_code", "airport_name", "datetime"] + HOURLY_VARIABLES
        df = df[cols]
        
        logger.info(f"{airport_code}: 成功获取 {len(df)} 条小时级数据")
        
        return df
        
    except requests.exceptions.RequestException as e:
        logger.error(f"{airport_code}: 请求失败 - {str(e)}")
        return pd.DataFrame()
    except Exception as e:
        logger.error(f"{airport_code}: 处理数据失败 - {str(e)}", exc_info=True)
        return pd.DataFrame()


def fetch_forecast_weather(
    airport_code: str,
    days: int = 7,
    session: requests.Session = None,
    logger: logging.Logger = None
) -> pd.DataFrame:
    """
    调用预报API获取未来N天的小时级预报
    
    参数:
        airport_code: 机场代码
        days: 预报天数，默认7天
        session: requests会话对象（可选）
        logger: 日志记录器（可选）
    
    返回:
        DataFrame，包含机场代码、机场名称、日期时间和所有天气变量
    """
    if airport_code not in AIRPORTS:
        if logger:
            logger.error(f"未知机场代码: {airport_code}")
        return pd.DataFrame()
    
    airport_info = AIRPORTS[airport_code]
    lat = airport_info["lat"]
    lon = airport_info["lon"]
    airport_name = airport_info["name"]
    timezone = airport_info["timezone"]
    
    # 构建API请求参数
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": ",".join(HOURLY_VARIABLES),
        "forecast_days": days,
        "timezone": timezone
    }
    
    # 如果没有提供session，创建临时session
    if session is None:
        session = create_session()
        close_session = True
    else:
        close_session = False
    
    try:
        if logger:
            logger.info(f"正在获取 {airport_code} ({airport_name}) 的 {days} 天天气预报")
        
        # 发送请求
        response = session.get(FORECAST_API_URL, params=params, timeout=30)
        
        if response.status_code != 200:
            if logger:
                logger.error(f"{airport_code}: HTTP {response.status_code} - {response.text[:200]}")
            return pd.DataFrame()
        
        data = response.json()
        
        # 检查是否有数据
        if "hourly" not in data:
            if logger:
                logger.warning(f"{airport_code}: API返回数据中没有hourly字段")
            return pd.DataFrame()
        
        hourly_data = data["hourly"]
        
        if not hourly_data or "time" not in hourly_data:
            if logger:
                logger.warning(f"{airport_code}: 没有时间数据")
            return pd.DataFrame()
        
        # 构建DataFrame
        df = pd.DataFrame({
            "datetime": pd.to_datetime(hourly_data["time"]),
            "temperature_2m": hourly_data.get("temperature_2m", [None] * len(hourly_data["time"])),
            "relative_humidity_2m": hourly_data.get("relative_humidity_2m", [None] * len(hourly_data["time"])),
            "precipitation": hourly_data.get("precipitation", [None] * len(hourly_data["time"])),
            "weather_code": hourly_data.get("weather_code", [None] * len(hourly_data["time"])),
            "wind_speed_10m": hourly_data.get("wind_speed_10m", [None] * len(hourly_data["time"])),
            "wind_gusts_10m": hourly_data.get("wind_gusts_10m", [None] * len(hourly_data["time"])),
            "visibility": hourly_data.get("visibility", [None] * len(hourly_data["time"])),
            "cloud_cover": hourly_data.get("cloud_cover", [None] * len(hourly_data["time"]))
        })
        
        # 添加机场信息
        df["airport_code"] = airport_code
        df["airport_name"] = airport_name
        
        # 重新排列列顺序
        cols = ["airport_code", "airport_name", "datetime"] + HOURLY_VARIABLES
        df = df[cols]
        
        if logger:
            logger.info(f"{airport_code}: 成功获取 {len(df)} 条小时级预报数据")
        
        return df
        
    except requests.exceptions.RequestException as e:
        if logger:
            logger.error(f"{airport_code}: 请求失败 - {str(e)}")
        return pd.DataFrame()
    except Exception as e:
        if logger:
            logger.error(f"{airport_code}: 处理数据失败 - {str(e)}", exc_info=True)
        return pd.DataFrame()
    finally:
        if close_session:
            session.close()


def calculate_flight_risk_score(row: pd.Series) -> int:
    """
    根据天气条件计算飞行风险评分 (1-5)
    
    评分标准:
    - 1: 优良 (晴朗、风速<20km/h、能见度>10km)
    - 2: 良好 (多云、轻微降水)
    - 3: 一般 (中等降水、风速20-40km/h)
    - 4: 较差 (大雨、低能见度<5km、强风)
    - 5: 恶劣 (雷暴、台风、能见度<1km)
    
    参数:
        row: 包含天气数据的Series
    
    返回:
        风险评分 (1-5)
    """
    weather_code = row.get("weather_code")
    wind_speed = row.get("wind_speed_10m", 0) or 0
    wind_gusts = row.get("wind_gusts_10m", 0) or 0
    visibility = row.get("visibility", 10000) or 10000  # 默认10km
    precipitation = row.get("precipitation", 0) or 0
    
    # 将能见度从米转换为公里
    visibility_km = visibility / 1000 if visibility else 10
    
    # 使用最大风速（风速和阵风）
    max_wind = max(wind_speed, wind_gusts)
    
    # 根据weather_code判断天气类型
    # 0: 晴天
    # 1-3: 多云
    # 45-48: 雾
    # 51-55: 毛毛雨
    # 61-65: 雨
    # 71-75: 雪
    # 80-82: 阵雨
    # 95-99: 雷暴
    
    risk_score = 1  # 默认优良
    
    # 恶劣天气条件（风险5）
    if weather_code is not None:
        if weather_code >= 95:  # 雷暴 (95-99)
            risk_score = 5
        elif weather_code >= 80 and precipitation > 10:  # 强阵雨且降水量大
            risk_score = 5
        elif visibility_km < 1:  # 能见度极低
            risk_score = 5
        elif max_wind > 60:  # 强风（>60km/h）
            risk_score = 5
    
    # 如果已经是5，直接返回
    if risk_score == 5:
        return risk_score
    
    # 较差天气条件（风险4）
    if weather_code is not None:
        if weather_code >= 80:  # 阵雨 (80-82)
            risk_score = 4
        elif weather_code >= 61 and precipitation > 5:  # 大雨
            risk_score = 4
        elif visibility_km < 5:  # 能见度低 (<5km)
            risk_score = 4
        elif max_wind > 40:  # 强风 (40-60km/h)
            risk_score = 4
    
    # 如果已经是4或5，直接返回
    if risk_score >= 4:
        return risk_score
    
    # 一般天气条件（风险3）
    if weather_code is not None:
        if weather_code >= 61:  # 雨 (61-65)
            risk_score = 3
        elif weather_code >= 51 and precipitation > 2:  # 毛毛雨但降水量较大
            risk_score = 3
        elif max_wind >= 20:  # 中等风速 (20-40km/h)
            risk_score = 3
        elif visibility_km < 10:  # 能见度一般 (<10km)
            risk_score = 3
    
    # 如果已经是3、4或5，直接返回
    if risk_score >= 3:
        return risk_score
    
    # 良好天气条件（风险2）
    if weather_code is not None:
        if weather_code >= 51:  # 毛毛雨 (51-55)
            risk_score = 2
        elif weather_code >= 45:  # 雾 (45-48)
            risk_score = 2
        elif weather_code >= 1:  # 多云 (1-3)
            risk_score = 2
        elif precipitation > 0:  # 有轻微降水
            risk_score = 2
    
    # 优良天气条件（风险1）
    # weather_code == 0 (晴天) 且其他条件良好
    if weather_code == 0 and max_wind < 20 and visibility_km >= 10:
        risk_score = 1
    
    return risk_score


def collect_weather_data(
    start_date: str,
    end_date: str,
    session: requests.Session = None,
    logger: logging.Logger = None
) -> pd.DataFrame:
    """
    采集指定日期范围的历史天气数据
    
    参数:
        start_date: 开始日期，格式 "YYYY-MM-DD"
        end_date: 结束日期，格式 "YYYY-MM-DD"
        session: requests会话对象（可选）
        logger: 日志记录器（可选）
    
    返回:
        包含所有机场天气数据的DataFrame
    """
    if logger is None:
        logger = setup_logging()
    
    # 如果没有提供session，创建临时session
    if session is None:
        session = create_session()
        close_session = True
    else:
        close_session = False
    
    logger.info(f"开始采集历史天气数据")
    logger.info(f"日期范围: {start_date} 至 {end_date}")
    logger.info(f"机场数量: {len(AIRPORTS)}")
    
    all_data = []
    total_airports = len(AIRPORTS)
    
    # 创建进度条
    if HAS_TQDM:
        airport_iterator = tqdm(AIRPORTS.items(), desc="采集进度", unit="机场")
    else:
        airport_iterator = AIRPORTS.items()
    
    try:
        for idx, (airport_code, airport_info) in enumerate(airport_iterator, 1):
            logger.info(f"[{idx}/{total_airports}] 正在采集 {airport_code} ({airport_info['name']}) 的天气数据")
            
            # 获取历史天气数据
            df = fetch_historical_weather(
                airport_code=airport_code,
                start_date=start_date,
                end_date=end_date,
                session=session,
                logger=logger
            )
            
            if not df.empty:
                # 计算风险评分
                df["risk_score"] = df.apply(calculate_flight_risk_score, axis=1)
                all_data.append(df)
                logger.info(f"{airport_code}: 已采集 {len(df)} 条数据，平均风险评分: {df['risk_score'].mean():.2f}")
            else:
                logger.warning(f"{airport_code}: 未获取到数据")
            
            # 请求间隔
            if idx < total_airports:
                time.sleep(REQUEST_DELAY)
        
        # 合并所有数据
        if all_data:
            combined_df = pd.concat(all_data, ignore_index=True)
            logger.info(f"采集完成！共采集 {len(combined_df)} 条小时级数据")
            return combined_df
        else:
            logger.warning("未采集到任何数据")
            return pd.DataFrame()
    finally:
        if close_session:
            session.close()


def aggregate_daily_stats(df: pd.DataFrame) -> pd.DataFrame:
    """
    将小时数据聚合为每日统计
    
    参数:
        df: 小时级天气数据DataFrame
    
    返回:
        日聚合统计DataFrame
    """
    if df.empty:
        return pd.DataFrame()
    
    # 确保datetime列是datetime类型
    if not pd.api.types.is_datetime64_any_dtype(df["datetime"]):
        df["datetime"] = pd.to_datetime(df["datetime"])
    
    # 添加日期列（不含时间）
    df["date"] = df["datetime"].dt.date
    
    # 按机场和日期分组聚合
    daily_stats = df.groupby(["airport_code", "airport_name", "date"]).agg({
        "temperature_2m": ["mean", "max", "min"],
        "precipitation": "sum",
        "wind_speed_10m": "mean",
        "wind_gusts_10m": "max",
        "visibility": "min",
        "weather_code": "max",  # 使用最差的天气代码
        "risk_score": "mean"
    }).reset_index()
    
    # 展平列名
    daily_stats.columns = [
        "airport_code",
        "airport_name",
        "date",
        "avg_temperature",
        "max_temperature",
        "min_temperature",
        "total_precipitation",
        "avg_wind_speed",
        "max_wind_gust",
        "min_visibility",
        "worst_weather_code",
        "avg_risk_score"
    ]
    
    # 将date列转换回datetime
    daily_stats["date"] = pd.to_datetime(daily_stats["date"])
    
    # 四舍五入数值列
    daily_stats["avg_temperature"] = daily_stats["avg_temperature"].round(2)
    daily_stats["max_temperature"] = daily_stats["max_temperature"].round(2)
    daily_stats["min_temperature"] = daily_stats["min_temperature"].round(2)
    daily_stats["total_precipitation"] = daily_stats["total_precipitation"].round(2)
    daily_stats["avg_wind_speed"] = daily_stats["avg_wind_speed"].round(2)
    daily_stats["max_wind_gust"] = daily_stats["max_wind_gust"].round(2)
    daily_stats["min_visibility"] = daily_stats["min_visibility"].round(0)
    daily_stats["avg_risk_score"] = daily_stats["avg_risk_score"].round(2)
    
    return daily_stats


def print_weather_summary(df_hourly: pd.DataFrame, df_daily: pd.DataFrame, logger: logging.Logger):
    """
    打印各机场天气概况
    
    参数:
        df_hourly: 小时级数据DataFrame
        df_daily: 日聚合数据DataFrame
        logger: 日志记录器
    """
    if df_hourly.empty:
        logger.info("无天气数据可显示")
        return
    
    logger.info("=" * 60)
    logger.info("天气数据采集概况")
    logger.info("=" * 60)
    
    # 总体统计
    logger.info(f"总记录数（小时级）: {len(df_hourly)}")
    logger.info(f"总记录数（日级）: {len(df_daily)}")
    logger.info(f"机场数量: {df_hourly['airport_code'].nunique()}")
    logger.info(f"日期范围: {df_hourly['datetime'].min()} 至 {df_hourly['datetime'].max()}")
    
    # 各机场统计
    logger.info("\n各机场天气概况:")
    for airport_code in sorted(df_hourly['airport_code'].unique()):
        airport_data = df_hourly[df_hourly['airport_code'] == airport_code]
        airport_name = airport_data['airport_name'].iloc[0]
        
        logger.info(f"\n  {airport_code} ({airport_name}):")
        logger.info(f"    记录数: {len(airport_data)}")
        logger.info(f"    平均气温: {airport_data['temperature_2m'].mean():.1f}°C")
        logger.info(f"    最高气温: {airport_data['temperature_2m'].max():.1f}°C")
        logger.info(f"    最低气温: {airport_data['temperature_2m'].min():.1f}°C")
        logger.info(f"    总降水量: {airport_data['precipitation'].sum():.1f}mm")
        logger.info(f"    平均风速: {airport_data['wind_speed_10m'].mean():.1f}km/h")
        logger.info(f"    最大阵风: {airport_data['wind_gusts_10m'].max():.1f}km/h")
        logger.info(f"    最低能见度: {airport_data['visibility'].min()/1000:.1f}km")
        logger.info(f"    平均风险评分: {airport_data['risk_score'].mean():.2f}")
        
        # 风险评分分布
        risk_dist = airport_data['risk_score'].value_counts().sort_index()
        logger.info(f"    风险评分分布:")
        for risk, count in risk_dist.items():
            logger.info(f"      风险{risk}: {count} 小时 ({count/len(airport_data)*100:.1f}%)")
    
    logger.info("=" * 60)


def main():
    """
    主函数：采集历史天气数据（默认：最近91天，与01保持一致）
    """
    parser = argparse.ArgumentParser(
        description="机场天气数据采集器 - 采集目标机场的历史天气数据（默认：最近91天）"
    )
    parser.add_argument(
        "--start",
        type=str,
        default=START_DATE,
        help=f"开始日期（格式: YYYY-MM-DD），默认: {START_DATE}（昨天往前90天，共91天）"
    )
    parser.add_argument(
        "--end",
        type=str,
        default=END_DATE,
        help=f"结束日期（格式: YYYY-MM-DD），默认: {END_DATE}（昨天，历史API不支持今天）"
    )
    
    args = parser.parse_args()
    
    # 设置日志
    logger = setup_logging()
    
    logger.info("=" * 60)
    logger.info("机场天气数据采集器 (Open-Meteo)")
    logger.info("=" * 60)
    
    # 验证日期格式
    try:
        datetime.strptime(args.start, "%Y-%m-%d")
        datetime.strptime(args.end, "%Y-%m-%d")
    except ValueError as e:
        logger.error(f"日期格式错误: {str(e)}")
        logger.error("请使用格式: YYYY-MM-DD")
        sys.exit(1)
    
    # 验证日期范围
    if args.start > args.end:
        logger.error("开始日期不能晚于结束日期")
        sys.exit(1)
    
    # 验证结束日期不超过今天（历史API通常不支持今天）
    try:
        end_dt = datetime.strptime(args.end, "%Y-%m-%d")
        today_dt = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        
        if end_dt >= today_dt:
            logger.warning(f"结束日期 ({args.end}) 是今天或未来日期")
            logger.warning("历史API通常不支持今天作为结束日期，将自动调整为昨天")
            # 注意：实际调整会在fetch_historical_weather函数中进行
    except ValueError:
        pass  # 已经在前面验证过了
    
    # 验证API URL
    logger.info(f"历史API URL: {HISTORICAL_API_URL}")
    logger.info(f"预报API URL: {FORECAST_API_URL}")
    
    # 创建会话
    session = create_session()
    
    try:
        # 采集历史天气数据
        df_hourly = collect_weather_data(
            start_date=args.start,
            end_date=args.end,
            session=session,
            logger=logger
        )
        
        if df_hourly.empty:
            logger.warning("未采集到任何数据，程序退出")
            return
        
        # 聚合为日统计数据
        logger.info("正在聚合日统计数据...")
        df_daily = aggregate_daily_stats(df_hourly)
        
        if df_daily.empty:
            logger.warning("日聚合数据为空")
        else:
            logger.info(f"日聚合完成，共 {len(df_daily)} 条记录")
        
        # 保存数据
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        output_dir = os.path.join(script_dir, *OUTPUT_DIR.split('/'))
        
        if not os.path.exists(output_dir):
            os.makedirs(output_dir)
            logger.info(f"创建输出目录: {output_dir}")
        
        # 保存小时级数据
        hourly_file = os.path.join(output_dir, "weather_hourly_raw.csv")
        try:
            df_hourly.to_csv(hourly_file, index=False, encoding='utf-8-sig')
            if os.path.exists(hourly_file):
                file_size = os.path.getsize(hourly_file)
                logger.info(f"小时级数据已保存到: {hourly_file}")
                logger.info(f"文件大小: {file_size} 字节，共 {len(df_hourly)} 条记录")
            else:
                logger.error(f"保存失败：文件不存在 - {hourly_file}")
        except Exception as e:
            logger.error(f"保存小时级数据时发生错误: {str(e)}", exc_info=True)
        
        # 保存日聚合数据
        if not df_daily.empty:
            daily_file = os.path.join(output_dir, "weather_daily_raw.csv")
            try:
                df_daily.to_csv(daily_file, index=False, encoding='utf-8-sig')
                if os.path.exists(daily_file):
                    file_size = os.path.getsize(daily_file)
                    logger.info(f"日聚合数据已保存到: {daily_file}")
                    logger.info(f"文件大小: {file_size} 字节，共 {len(df_daily)} 条记录")
                else:
                    logger.error(f"保存失败：文件不存在 - {daily_file}")
            except Exception as e:
                logger.error(f"保存日聚合数据时发生错误: {str(e)}", exc_info=True)
        
        # 打印天气概况
        print_weather_summary(df_hourly, df_daily, logger)
        
        logger.info("采集任务完成！")
        
    except KeyboardInterrupt:
        logger.warning("用户中断采集")
    except Exception as e:
        logger.error(f"采集过程中发生错误: {str(e)}", exc_info=True)
    finally:
        session.close()


if __name__ == "__main__":
    main()

