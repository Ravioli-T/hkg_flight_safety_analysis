"""
香港机场历史航班数据采集器
采集飞往日本的历史航班数据（默认：从今天起往前91天）
数据源：香港机场开放数据API（免费，无需注册）
API支持范围：D-91到D+14（今天往前91天到往后14天）
"""
import os
import sys
import json
import time
import random
import argparse
import logging
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple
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
API_BASE_URL = "https://www.hongkongairport.com/flightinfo-rest/rest/flights/past"

# 采集日期范围：默认从今天起往前91天（API支持的最大历史范围）
# 动态计算：今天往前91天到今天
_today = datetime.now()
_start_date = _today - timedelta(days=91)
START_DATE = _start_date.strftime("%Y-%m-%d")
END_DATE = _today.strftime("%Y-%m-%d")

# 目标日本机场（用于筛选目的地）
TARGET_DESTINATIONS = {
    "NRT": "东京成田",
    "HND": "东京羽田",
    "KIX": "大阪关西",
    "CTS": "札幌新千岁",
    "OKA": "冲绳那霸",
    "FUK": "福冈"
}

# 目标航空公司（IATA代码）
# 传统航空
TARGET_AIRLINES = {
    "CX": "Cathay Pacific",      # 国泰航空
    "JL": "Japan Airlines",       # 日本航空
    "NH": "All Nippon Airways",   # 全日空
    "HX": "Hong Kong Airlines",   # 香港航空
    "MH": "Malaysia Airlines",    # 马来西亚航空
    # 廉航
    "UO": "HK Express",           # 香港快运
    "MM": "Peach Aviation",       # 乐桃航空
}

# ICAO到IATA航空公司代码映射（API返回的是ICAO代码）
ICAO_TO_IATA = {
    # 传统航空
    "CPA": "CX",    # Cathay Pacific (国泰航空)
    "JAL": "JL",    # Japan Airlines (日本航空)
    "ANA": "NH",    # All Nippon Airways (全日空)
    "CRK": "HX",    # Hong Kong Airlines (香港航空)
    "MAS": "MH",    # Malaysia Airlines (马来西亚航空)
    # 廉航
    "HKE": "UO",    # HK Express (香港快运)
    "APJ": "MM",    # Peach Aviation (乐桃航空)
}

# 数据输出目录
OUTPUT_DIR = "data/raw"
LOG_DIR = "logs"


def setup_logging() -> logging.Logger:
    """
    配置日志系统
    """
    if not os.path.exists(LOG_DIR):
        os.makedirs(LOG_DIR)
    
    log_file = os.path.join(LOG_DIR, "flights_collection.log")
    
    # 配置日志格式
    log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'
    
    # 创建logger
    logger = logging.getLogger("hkairport_collector")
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
        backoff_factor=5,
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
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
        'Referer': 'https://www.hongkongairport.com/'
    })
    
    return session


def check_date_range(date: str, logger: logging.Logger) -> bool:
    """
    检查日期是否在API支持的有效范围内（D-91到D+14）
    
    参数:
        date: 日期字符串，格式 "YYYY-MM-DD"
        logger: 日志记录器
    
    返回:
        如果日期在有效范围内返回True，否则返回False
    """
    try:
        target_date = datetime.strptime(date, "%Y-%m-%d")
        today = datetime.now()
        days_diff = (target_date - today).days
        
        # API支持范围：D-91到D+14（今天往前91天到往后14天）
        if days_diff < -91 or days_diff > 14:
            logger.warning(f"日期 {date}: 超出API支持范围（D-91到D+14），当前距今天 {days_diff} 天")
            return False
        return True
    except ValueError:
        logger.error(f"日期格式错误: {date}")
        return False


def fetch_flights_by_date(session: requests.Session, date: str, logger: logging.Logger, max_retries: int = 3) -> List[Dict]:
    """
    获取指定日期的历史航班数据（带重试机制）
    
    参数:
        session: requests会话对象
        date: 日期字符串，格式 "YYYY-MM-DD"
        logger: 日志记录器
        max_retries: 最大重试次数，默认3次
    
    返回:
        该日期所有出港航班列表，如果失败返回空列表
    """
    # 检查日期是否在有效范围内
    if not check_date_range(date, logger):
        return []
    
    url = f"{API_BASE_URL}?date={date}&lang=en&cargo=false&arrival=false"
    
    # 重试逻辑
    for attempt in range(1, max_retries + 1):
        try:
            # 增加超时时间：30秒连接超时，60秒读取超时
            response = session.get(url, timeout=(30, 60))
            
            # 如果成功，返回数据
            if response.status_code == 200:
                try:
                    data = response.json()
                    if isinstance(data, list):
                        if attempt > 1:
                            logger.info(f"日期 {date}: 第{attempt}次尝试成功，共 {len(data)} 条记录")
                        else:
                            logger.info(f"日期 {date}: 成功获取数据，共 {len(data)} 条记录")
                        return data
                    else:
                        logger.warning(f"日期 {date}: API返回数据格式异常，期望list，实际{type(data)}")
                        logger.debug(f"响应内容: {response.text[:500]}")
                        return []
                except json.JSONDecodeError as e:
                    logger.error(f"日期 {date}: JSON解析失败 - {str(e)}")
                    logger.debug(f"响应内容: {response.text[:500]}")
                    return []
            
            # 处理400错误，记录API返回的详细错误信息
            elif response.status_code == 400:
                try:
                    error_data = response.json()
                    error_msg = error_data.get("message", "未知错误")
                    logger.error(f"日期 {date}: API返回400错误 - {error_msg}")
                except:
                    logger.error(f"日期 {date}: API返回400错误，响应内容: {response.text[:500]}")
                return []  # 400错误不重试
            
            # 其他HTTP错误
            else:
                if attempt < max_retries:
                    logger.warning(f"日期 {date}: HTTP {response.status_code}，第{attempt}次尝试失败，{5 * attempt}秒后重试...")
                    time.sleep(5 * attempt)
                    continue
                else:
                    response.raise_for_status()
                    
        except requests.exceptions.Timeout as e:
            if attempt < max_retries:
                logger.warning(f"日期 {date}: 请求超时（第{attempt}次尝试），{5 * attempt}秒后重试...")
                time.sleep(5 * attempt)
                continue
            else:
                logger.error(f"日期 {date}: 请求超时（已重试{max_retries}次）- {str(e)}")
                return []
                
        except requests.exceptions.RequestException as e:
            if attempt < max_retries:
                logger.warning(f"日期 {date}: 请求失败（第{attempt}次尝试）- {str(e)}，{5 * attempt}秒后重试...")
                time.sleep(5 * attempt)
                continue
            else:
                logger.error(f"日期 {date}: 请求失败（已重试{max_retries}次）- {str(e)}")
                return []
                
        except Exception as e:
            logger.error(f"日期 {date}: 未知错误 - {str(e)}")
            return []
    
    return []


def parse_flight_data(raw_data: List[Dict], date: str, logger: logging.Logger) -> List[Dict]:
    """
    解析API返回的嵌套JSON结构，提取航班信息
    
    参数:
        raw_data: API返回的原始数据列表
        date: 日期字符串
        logger: 日志记录器
    
    返回:
        解析后的航班信息列表
    """
    flights = []
    
    if not raw_data:
        return flights
    
    # API返回结构：[{date, arrival, cargo, list: [{flight: [...], destination, terminal, ...}]}]
    for day_data in raw_data:
        if not isinstance(day_data, dict):
            continue
        
        flight_list = day_data.get("list", [])
        if not flight_list:
            continue
        
        for flight_item in flight_list:
            if not isinstance(flight_item, dict):
                continue
            
            # 获取目的地（API返回的是数组格式）
            destinations = flight_item.get("destination", [])
            if not destinations or not isinstance(destinations, list):
                continue
            
            # 获取航班信息列表（一个航班号可能对应多个目的地，代码共享航班）
            flight_info_list = flight_item.get("flight", [])
            if not flight_info_list:
                continue
            
            # 提取其他信息
            terminal = flight_item.get("terminal", "")
            aisle = flight_item.get("aisle", "")
            gate = flight_item.get("gate", "")
            scheduled_time = flight_item.get("time", "")
            status = flight_item.get("status", "")
            status_code = flight_item.get("statusCode")
            
            # 处理每个目的地和航班信息
            for destination in destinations:
                if not destination or not isinstance(destination, str):
                    continue
                
                destination = destination.strip()
                
                # 处理每个航班信息
                for flight_info in flight_info_list:
                    if not isinstance(flight_info, dict):
                        continue
                    
                    flight_number = flight_info.get("no", "").strip()
                    airline_icao = flight_info.get("airline", "").strip()
                    
                    if not flight_number or not airline_icao:
                        continue
                    
                    # 方法1：将ICAO代码转换为IATA代码
                    airline_code = ICAO_TO_IATA.get(airline_icao, None)
                    
                    # 方法2：如果ICAO映射失败，尝试从航班号中提取IATA代码
                    # 注意：9C和D7也是2字符代码（只是第一个字符是数字）
                    if airline_code is None or airline_code not in TARGET_AIRLINES:
                        # 从航班号提取航空公司代码（去除空格后取前2个字符）
                        flight_code = flight_number.replace(" ", "").upper()
                        if len(flight_code) >= 2:
                            # 尝试2字符代码（如CX, UO, CI, 9C, D7）
                            potential_code = flight_code[:2]
                            if potential_code in TARGET_AIRLINES:
                                airline_code = potential_code
                                logger.debug(f"从航班号提取航空公司代码: {flight_number} -> {airline_code} (ICAO: {airline_icao})")
                    
                    # 如果仍然无法确定航空公司代码，跳过
                    if airline_code is None or airline_code not in TARGET_AIRLINES:
                        # 记录被跳过的航班（仅在调试模式下，避免日志过多）
                        # 只记录飞往日本目的地的航班
                        if destination in TARGET_DESTINATIONS:
                            logger.debug(f"跳过航班: {flight_number} (ICAO: {airline_icao}, 目的地: {destination}) - 不在目标航空公司列表中")
                        continue
                    
                    # 构建航班记录
                    flight_record = {
                        "date": date,
                        "flight_number": flight_number,
                        "airline_code": airline_code,
                        "airline_name": TARGET_AIRLINES.get(airline_code, ""),
                        "destination": destination,
                        "destination_name": TARGET_DESTINATIONS.get(destination, ""),
                        "scheduled_time": scheduled_time,
                        "terminal": str(terminal) if terminal else "",
                        "gate": str(gate) if gate else "",
                        "aircraft_type": "",  # API不返回机型信息
                        "status": status if status else "",
                        "status_code": str(status_code) if status_code is not None else "",
                        "collection_timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    }
                    
                    flights.append(flight_record)
    
    logger.debug(f"日期 {date}: 解析得到 {len(flights)} 条航班记录")
    return flights


def filter_japan_flights(flights: List[Dict], logger: logging.Logger) -> List[Dict]:
    """
    筛选目的地为日本6个目标机场的航班，以及目标航空公司的航班
    
    参数:
        flights: 航班信息列表
        logger: 日志记录器
    
    返回:
        符合条件的航班列表
    """
    filtered_flights = []
    
    for flight in flights:
        destination = flight.get("destination", "")
        airline_code = flight.get("airline_code", "")
        
        # 筛选条件：目的地为日本6个机场之一，且航空公司为目标航空公司之一
        if destination in TARGET_DESTINATIONS and airline_code in TARGET_AIRLINES:
            filtered_flights.append(flight)
    
    logger.debug(f"筛选后保留 {len(filtered_flights)} 条航班记录（原始 {len(flights)} 条）")
    return filtered_flights


def generate_date_range(start_date: str, end_date: str, sample_mode: bool = False, filter_valid: bool = True) -> Tuple[List[str], Dict]:
    """
    生成日期范围内的所有日期列表，并可选择过滤掉超出API支持范围的日期
    
    参数:
        start_date: 开始日期，格式 "YYYY-MM-DD"
        end_date: 结束日期，格式 "YYYY-MM-DD"
        sample_mode: 如果为True，只返回每周一（用于测试）
        filter_valid: 如果为True，只返回在API支持范围内的日期（D-91到D+14）
    
    返回:
        (日期字符串列表, 统计信息字典)
    """
    start = datetime.strptime(start_date, "%Y-%m-%d")
    end = datetime.strptime(end_date, "%Y-%m-%d")
    today = datetime.now()
    
    all_dates = []
    valid_dates = []
    invalid_dates = []
    
    current = start
    
    while current <= end:
        date_str = current.strftime("%Y-%m-%d")
        days_diff = (current - today).days
        
        # 检查是否在有效范围内（D-91到D+14）
        is_valid = not filter_valid or (-91 <= days_diff <= 14)
        
        if sample_mode:
            # 采样模式：只采集周一（weekday()返回0表示周一）
            if current.weekday() == 0:
                all_dates.append(date_str)
                if is_valid:
                    valid_dates.append(date_str)
                else:
                    invalid_dates.append(date_str)
        else:
            all_dates.append(date_str)
            if is_valid:
                valid_dates.append(date_str)
            else:
                invalid_dates.append(date_str)
        
        current += timedelta(days=1)
    
    stats = {
        "总日期数": len(all_dates),
        "有效日期数": len(valid_dates),
        "无效日期数": len(invalid_dates),
        "最早有效日期": min(valid_dates) if valid_dates else None,
        "最晚有效日期": max(valid_dates) if valid_dates else None,
    }
    
    return (valid_dates if filter_valid else all_dates, stats)


def save_temp_data(df: pd.DataFrame, file_prefix: str, logger: logging.Logger):
    """
    保存临时数据文件（防止中断丢失数据）
    
    参数:
        df: 要保存的DataFrame
        file_prefix: 文件前缀
        logger: 日志记录器
    """
    # 使用绝对路径
    script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # 处理相对路径，确保使用正确的路径分隔符
    output_dir = os.path.join(script_dir, *OUTPUT_DIR.split('/'))
    
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
    
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    temp_file = os.path.join(output_dir, f"{file_prefix}_temp_{timestamp}.csv")
    
    try:
        # 保存为UTF-8 with BOM格式（Excel兼容）
        df.to_csv(temp_file, index=False, encoding='utf-8-sig')
        
        # 验证文件是否保存成功
        if os.path.exists(temp_file):
            file_size = os.path.getsize(temp_file)
            logger.info(f"临时数据已保存: {temp_file} ({len(df)} 条记录, {file_size} 字节)")
        else:
            logger.error(f"临时数据保存失败：文件不存在 - {temp_file}")
    except Exception as e:
        logger.error(f"保存临时数据失败: {str(e)}", exc_info=True)


def collect_summer_flights(
    start_date: str,
    end_date: str,
    sample_mode: bool = False,
    logger: Optional[logging.Logger] = None
) -> pd.DataFrame:
    """
    主采集函数：采集指定日期范围内的航班数据
    
    参数:
        start_date: 开始日期
        end_date: 结束日期
        sample_mode: 采样模式（每周一天）
        logger: 日志记录器
    
    返回:
        包含所有航班数据的DataFrame
    """
    if logger is None:
        logger = setup_logging()
    
    # 生成日期列表（自动过滤超出API支持范围的日期）
    dates, date_stats = generate_date_range(start_date, end_date, sample_mode, filter_valid=True)
    total_dates = len(dates)
    
    logger.info(f"开始采集航班数据")
    logger.info(f"请求日期范围: {start_date} 至 {end_date}")
    logger.info(f"模式: {'采样模式（每周一）' if sample_mode else '完整采集'}")
    logger.info(f"API支持范围: D-91 至 D+14（今天往前91天到往后14天）")
    logger.info(f"有效日期数: {date_stats['有效日期数']} / {date_stats['总日期数']}")
    
    if date_stats['无效日期数'] > 0:
        logger.warning(f"警告: {date_stats['无效日期数']} 个日期超出API支持范围，将被跳过")
        if date_stats['最早有效日期']:
            logger.info(f"最早可采集日期: {date_stats['最早有效日期']}")
        if date_stats['最晚有效日期']:
            logger.info(f"最晚可采集日期: {date_stats['最晚有效日期']}")
    
    if total_dates == 0:
        logger.error("没有可采集的有效日期，程序退出")
        return pd.DataFrame()
    
    # 创建会话
    session = create_session()
    
    # 存储所有航班数据
    all_flights = []
    
    # 创建进度条
    if HAS_TQDM:
        date_iterator = tqdm(dates, desc="采集进度", unit="天")
    else:
        date_iterator = dates
    
    # 遍历日期进行采集
    for idx, date in enumerate(date_iterator, 1):
        logger.info(f"[{idx}/{total_dates}] 正在采集日期: {date}")
        
        # 获取原始数据
        raw_data = fetch_flights_by_date(session, date, logger)
        
        if not raw_data:
            logger.warning(f"日期 {date}: 未获取到数据，跳过")
            # 随机延迟，避免请求过快
            time.sleep(random.uniform(1, 2))
            if HAS_TQDM:
                date_iterator.set_postfix({"当前日期": date, "已采集": len(all_flights), "状态": "无数据"})
            continue
        
        # 解析数据
        flights = parse_flight_data(raw_data, date, logger)
        
        if not flights:
            logger.warning(f"日期 {date}: 解析后无航班数据")
            if HAS_TQDM:
                date_iterator.set_postfix({"当前日期": date, "已采集": len(all_flights), "状态": "无航班"})
        else:
            # 筛选日本航班
            japan_flights = filter_japan_flights(flights, logger)
            
            if japan_flights:
                all_flights.extend(japan_flights)
                logger.info(f"日期 {date}: 采集到 {len(japan_flights)} 条日本航班数据")
                if HAS_TQDM:
                    date_iterator.set_postfix({"当前日期": date, "已采集": len(all_flights), "本次": len(japan_flights)})
            else:
                logger.warning(f"日期 {date}: 无符合条件的日本航班")
                if HAS_TQDM:
                    date_iterator.set_postfix({"当前日期": date, "已采集": len(all_flights), "状态": "无日本航班"})
        
        # 每10天保存一次临时文件
        if idx % 10 == 0 and all_flights:
            temp_df = pd.DataFrame(all_flights)
            save_temp_data(temp_df, "flights_raw", logger)
        
        # 随机延迟2-4秒，避免请求过快和API限制
        if idx < total_dates:
            delay = random.uniform(2, 4)
            time.sleep(delay)
    
    # 转换为DataFrame
    if all_flights:
        df = pd.DataFrame(all_flights)
        logger.info(f"采集完成！共采集 {len(df)} 条航班数据")
        return df
    else:
        logger.warning("未采集到任何航班数据")
        return pd.DataFrame()


def calculate_statistics(df: pd.DataFrame, logger: logging.Logger) -> Dict:
    """
    计算采集统计信息
    
    参数:
        df: 航班数据DataFrame
        logger: 日志记录器
    
    返回:
        统计信息字典
    """
    if df.empty:
        return {}
    
    stats = {
        "总航班数": len(df),
        "采集日期数": df["date"].nunique(),
        "日均航班数": round(len(df) / df["date"].nunique(), 2) if df["date"].nunique() > 0 else 0
    }
    
    # 各航空公司航班数分布
    airline_counts = df["airline_code"].value_counts().to_dict()
    stats["航空公司分布"] = {
        f"{code} ({TARGET_AIRLINES.get(code, '')})": count
        for code, count in airline_counts.items()
    }
    
    # 各目的地航班数分布
    destination_counts = df["destination"].value_counts().to_dict()
    stats["目的地分布"] = {
        f"{dest} ({TARGET_DESTINATIONS.get(dest, '')})": count
        for dest, count in destination_counts.items()
    }
    
    # 各状态分布
    if "status" in df.columns:
        status_counts = df["status"].value_counts().to_dict()
        stats["状态分布"] = status_counts
    
    return stats


def print_statistics(stats: Dict, logger: logging.Logger):
    """
    打印统计信息
    
    参数:
        stats: 统计信息字典
        logger: 日志记录器
    """
    if not stats:
        logger.info("无统计数据")
        return
    
    logger.info("=" * 60)
    logger.info("采集统计信息")
    logger.info("=" * 60)
    
    logger.info(f"总航班数: {stats.get('总航班数', 0)}")
    logger.info(f"采集日期数: {stats.get('采集日期数', 0)}")
    logger.info(f"日均航班数: {stats.get('日均航班数', 0)}")
    
    if "航空公司分布" in stats:
        logger.info("\n航空公司分布:")
        for airline, count in stats["航空公司分布"].items():
            logger.info(f"  {airline}: {count} 班")
    
    if "目的地分布" in stats:
        logger.info("\n目的地分布:")
        for dest, count in stats["目的地分布"].items():
            logger.info(f"  {dest}: {count} 班")
    
    if "状态分布" in stats:
        logger.info("\n状态分布:")
        for status, count in stats["状态分布"].items():
            logger.info(f"  {status}: {count} 班")
    
    logger.info("=" * 60)


def main():
    """
    主函数：处理命令行参数并执行采集流程
    """
    parser = argparse.ArgumentParser(
        description="香港机场历史航班数据采集器 - 采集飞往日本的历史航班数据（默认：最近91天）"
    )
    parser.add_argument(
        "--sample",
        action="store_true",
        help="采样模式：只采集每周一的数据（用于测试，减少请求量）"
    )
    parser.add_argument(
        "--start",
        type=str,
        default=START_DATE,
        help=f"开始日期（格式: YYYY-MM-DD），默认: {START_DATE}（今天往前91天）"
    )
    parser.add_argument(
        "--end",
        type=str,
        default=END_DATE,
        help=f"结束日期（格式: YYYY-MM-DD），默认: {END_DATE}（今天）"
    )
    
    args = parser.parse_args()
    
    # 设置日志
    logger = setup_logging()
    
    logger.info("=" * 60)
    logger.info("香港机场历史航班数据采集器")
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
    
    # 执行采集
    try:
        df = collect_summer_flights(
            start_date=args.start,
            end_date=args.end,
            sample_mode=args.sample,
            logger=logger
        )
        
        if df.empty:
            logger.warning("未采集到任何数据，程序退出")
            sys.exit(0)
        
        # 保存数据
        # 使用绝对路径，确保文件保存到正确位置
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # 处理相对路径，确保使用正确的路径分隔符
        output_dir = os.path.join(script_dir, *OUTPUT_DIR.split('/'))
        
        if not os.path.exists(output_dir):
            os.makedirs(output_dir)
            logger.info(f"创建输出目录: {output_dir}")
        
        output_file = os.path.join(output_dir, "flights_raw.csv")
        
        try:
            # 保存数据
            df.to_csv(output_file, index=False, encoding='utf-8-sig')
            
            # 验证文件是否真的保存成功
            if os.path.exists(output_file):
                file_size = os.path.getsize(output_file)
                logger.info(f"数据已成功保存到: {output_file}")
                logger.info(f"文件大小: {file_size} 字节")
                logger.info(f"共 {len(df)} 条记录")
            else:
                logger.error(f"保存失败：文件不存在 - {output_file}")
                sys.exit(1)
                
        except Exception as e:
            logger.error(f"保存数据时发生错误: {str(e)}", exc_info=True)
            logger.error(f"尝试保存到: {output_file}")
            sys.exit(1)
        
        # 计算并打印统计信息
        stats = calculate_statistics(df, logger)
        print_statistics(stats, logger)
        
        logger.info("采集任务完成！")
        
    except KeyboardInterrupt:
        logger.warning("用户中断采集")
        sys.exit(1)
    except Exception as e:
        logger.error(f"采集过程中发生错误: {str(e)}", exc_info=True)
        sys.exit(1)


if __name__ == "__main__":
    main()

