"""
航空公司安全评级数据采集器
采集目标航空公司在 AirlineRatings.com 的安全评级数据
数据源：https://www.airlineratings.com/
"""
import os
import sys
import re
import time
import random
import logging
import importlib.util
from datetime import datetime
from typing import Dict, Optional
import pandas as pd
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 从01文件导入航空公司配置，保持一致性
_collectors_dir = os.path.dirname(os.path.abspath(__file__))
_collector01_path = os.path.join(_collectors_dir, "01_hkairport_flights_collector.py")
_spec = importlib.util.spec_from_file_location("collector01", _collector01_path)
_collector01 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_collector01)
TARGET_AIRLINES = _collector01.TARGET_AIRLINES

# 目标URL配置（使用01中的航空公司名称，共8家）
AIRLINE_URLS = {
    # 传统航空
    "CX": {
        "name": TARGET_AIRLINES["CX"],  # "Cathay Pacific"
        "url": "https://www.airlineratings.com/airlines/cathay-pacific/"
    },
    "JL": {
        "name": TARGET_AIRLINES["JL"],  # "Japan Airlines"
        "url": "https://www.airlineratings.com/airlines/japan-airlines/"
    },
    "NH": {
        "name": TARGET_AIRLINES["NH"],  # "All Nippon Airways"
        "url": "https://www.airlineratings.com/airlines/all-nippon-airways-ana/"
    },
    "HX": {
        "name": TARGET_AIRLINES["HX"],  # "Hong Kong Airlines"
        "url": "https://www.airlineratings.com/airlines/hong-kong-airlines/"
    },
    "MH": {
        "name": TARGET_AIRLINES["MH"],  # "Malaysia Airlines"
        "url": "https://www.airlineratings.com/airlines/malaysia-airlines/"
    },
    # 廉航
    "UO": {
        "name": TARGET_AIRLINES["UO"],  # "HK Express"
        "url": "https://www.airlineratings.com/airlines/hk-express/"
    },
    "MM": {
        "name": TARGET_AIRLINES["MM"],  # "Peach Aviation"
        "url": "https://www.airlineratings.com/airlines/peach-air/"
    }
}

# 数据输出目录
OUTPUT_DIR = "data/raw"
LOG_DIR = "logs"

# 请求超时时间（秒）
REQUEST_TIMEOUT = 10


def setup_logging() -> logging.Logger:
    """
    配置日志系统
    """
    if not os.path.exists(LOG_DIR):
        os.makedirs(LOG_DIR)
    
    log_file = os.path.join(LOG_DIR, "safety_ratings_collection.log")
    
    # 配置日志格式
    log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'
    
    # 创建logger
    logger = logging.getLogger("airlineratings_collector")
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
    
    # 设置请求头（使用真实的Chrome User-Agent）
    session.headers.update({
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.9',
        'Accept-Encoding': 'gzip, deflate, br',
        'Connection': 'keep-alive',
        'Upgrade-Insecure-Requests': '1',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Cache-Control': 'max-age=0'
    })
    
    return session


def parse_star_rating(element) -> Optional[int]:
    """
    通用星级解析函数
    支持多种HTML结构（filled stars, rating数字等）
    支持"7+"格式和"7/7"格式
    
    参数:
        element: BeautifulSoup元素或字符串
    
    返回:
        整数星级（1-7），如果无法解析返回None
    """
    if element is None:
        return None
    
    # 如果是BeautifulSoup元素，获取文本
    if hasattr(element, 'get_text'):
        text = element.get_text(strip=True)
    else:
        text = str(element).strip()
    
    # 尝试提取"7+"格式（Seven Star PLUS）
    plus_match = re.search(r'(\d+)\+', text, re.I)
    if plus_match:
        rating = int(plus_match.group(1))
        if 1 <= rating <= 7:
            return rating
    
    # 尝试提取"7/7"格式
    fraction_match = re.search(r'(\d+)/\d+', text)
    if fraction_match:
        rating = int(fraction_match.group(1))
        if 1 <= rating <= 7:
            return rating
    
    # 尝试直接提取数字（1-7）
    numbers = re.findall(r'\b([1-7])\b', text)
    if numbers:
        return int(numbers[0])
    
    # 尝试查找星级相关的class或属性
    if hasattr(element, 'find_all'):
        # 查找filled star相关的元素
        filled_stars = element.find_all(class_=re.compile(r'star.*fill|fill.*star|rating.*fill|active.*star', re.I))
        if filled_stars:
            return len(filled_stars)
        
        # 查找rating相关的数字
        rating_elem = element.find(class_=re.compile(r'rating|score|star', re.I))
        if rating_elem:
            rating_text = rating_elem.get_text(strip=True)
            # 再次尝试提取"7+"格式
            plus_match = re.search(r'(\d+)\+', rating_text, re.I)
            if plus_match:
                rating = int(plus_match.group(1))
                if 1 <= rating <= 7:
                    return rating
            numbers = re.findall(r'\b([1-7])\b', rating_text)
            if numbers:
                return int(numbers[0])
    
    return None


def parse_passenger_experience_rating(element) -> Optional[float]:
    """
    解析Passenger Experience评分（可能是小数格式，如4.8，或星级格式）
    
    参数:
        element: BeautifulSoup元素或字符串
    
    返回:
        浮点数评分或整数星级，如果无法解析返回None
    """
    if element is None:
        return None
    
    # 如果是BeautifulSoup元素，获取文本
    if hasattr(element, 'get_text'):
        text = element.get_text(strip=True)
    else:
        text = str(element).strip()
    
    # 先尝试提取小数格式（如4.8）
    decimal_match = re.search(r'(\d+\.\d+)', text)
    if decimal_match:
        try:
            rating = float(decimal_match.group(1))
            if 0 <= rating <= 10:  # 通常评分范围是0-10
                return rating
        except ValueError:
            pass
    
    # 如果找不到小数，尝试提取整数（可能是星级）
    star_rating = parse_star_rating(element)
    if star_rating:
        return float(star_rating)
    
    return None


def scrape_airline_safety(airline_code: str, airline_info: dict, session: requests.Session, logger: logging.Logger) -> dict:
    """
    爬取单个航空公司的安全评级数据
    
    参数:
        airline_code: 航空公司代码
        airline_info: 航空公司信息字典（包含name和url）
        session: requests会话对象
        logger: 日志记录器
    
    返回:
        包含所有字段的字典
    """
    url = airline_info["url"]
    airline_name = airline_info["name"]
    
    result = {
        "airline_code": airline_code,
        "airline_name": airline_name,
        "scrape_url": url,
        "scrape_timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "scrape_success": False,
        "safety_rating_stars": None,
        "product_rating_stars": None,
        "passenger_experience_rating": None
    }
    
    # 重试逻辑（最多3次）
    max_retries = 3
    response = None
    for attempt in range(1, max_retries + 1):
        try:
            if attempt == 1:
                logger.info(f"正在爬取 {airline_code} ({airline_name}): {url}")
            else:
                logger.info(f"{airline_code}: 第{attempt}次尝试爬取...")
            
            # 发送GET请求
            response = session.get(url, timeout=REQUEST_TIMEOUT)
            
            # 检查HTTP状态码
            if response.status_code == 403:
                logger.warning(f"{airline_code}: 收到403 Forbidden，可能被反爬虫拦截")
                return result
            elif response.status_code == 429:
                logger.warning(f"{airline_code}: 收到429 Too Many Requests，请求过于频繁")
                if attempt < max_retries:
                    wait_time = 5 * attempt  # 等待时间递增：5秒、10秒
                    logger.info(f"{airline_code}: 等待 {wait_time} 秒后重试...")
                    time.sleep(wait_time)
                    continue
                return result
            elif response.status_code != 200:
                logger.warning(f"{airline_code}: HTTP {response.status_code}")
                if attempt < max_retries and response.status_code >= 500:
                    # 5xx错误可以重试
                    wait_time = 3 * attempt
                    logger.info(f"{airline_code}: 等待 {wait_time} 秒后重试...")
                    time.sleep(wait_time)
                    continue
                return result
            
            # 请求成功，跳出重试循环
            break
            
        except requests.exceptions.Timeout as e:
            if attempt < max_retries:
                wait_time = 5 * attempt  # 等待时间递增：5秒、10秒
                logger.warning(f"{airline_code}: 请求超时（第{attempt}次尝试），{wait_time}秒后重试...")
                time.sleep(wait_time)
                continue
            else:
                logger.error(f"{airline_code}: 请求超时（已重试{max_retries}次）- {str(e)}")
                return result
        except requests.exceptions.ConnectionError as e:
            if attempt < max_retries:
                wait_time = 5 * attempt
                logger.warning(f"{airline_code}: 连接错误（第{attempt}次尝试）- {str(e)}，{wait_time}秒后重试...")
                time.sleep(wait_time)
                continue
            else:
                logger.error(f"{airline_code}: 连接错误（已重试{max_retries}次）- {str(e)}")
                return result
        except requests.exceptions.RequestException as e:
            if attempt < max_retries:
                wait_time = 3 * attempt
                logger.warning(f"{airline_code}: 请求异常（第{attempt}次尝试）- {str(e)}，{wait_time}秒后重试...")
                time.sleep(wait_time)
                continue
            else:
                logger.error(f"{airline_code}: 请求异常（已重试{max_retries}次）- {str(e)}")
                return result
    
    # 如果所有重试都失败，返回结果
    if response is None or response.status_code != 200:
        logger.error(f"{airline_code}: 所有重试均失败，无法获取数据")
        return result
    
    try:
        # 解析HTML
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # 提取安全星级 (Safety Rating)
        safety_rating = None
        # 尝试多种选择器，包括查找包含"Seven Star PLUS"或"Safety Rated"的元素
        safety_selectors = [
            soup.find(string=re.compile(r'Seven Star PLUS|Safety Rated', re.I)),
            soup.find(class_=re.compile(r'safety.*rating|rating.*safety', re.I)),
            soup.find('div', {'data-rating': re.compile(r'safety', re.I)}),
            soup.find(string=re.compile(r'Safety Rating', re.I)),
            soup.find('span', string=re.compile(r'Safety Rating', re.I)),
            soup.find('h2', string=re.compile(r'Safety', re.I)),
            soup.find('h3', string=re.compile(r'Safety', re.I)),
        ]
        for selector in safety_selectors:
            if selector:
                # 查找父元素或兄弟元素中的数字
                if hasattr(selector, 'find_parent'):
                    parent = selector.find_parent()
                    if parent:
                        # 在父元素中查找数字
                        safety_rating = parse_star_rating(parent)
                        if safety_rating:
                            break
                        # 查找父元素的兄弟元素
                        if hasattr(parent, 'find_next_sibling'):
                            sibling = parent.find_next_sibling()
                            if sibling:
                                safety_rating = parse_star_rating(sibling)
                                if safety_rating:
                                    break
                safety_rating = parse_star_rating(selector)
                if safety_rating:
                    break
        
        # 如果还没找到，尝试查找所有包含"Safety"的元素
        if not safety_rating:
            safety_elements = soup.find_all(string=re.compile(r'Safety|Seven Star', re.I))
            for elem in safety_elements:
                parent = elem.find_parent() if hasattr(elem, 'find_parent') else None
                if parent:
                    # 在父元素及其周围查找
                    safety_rating = parse_star_rating(parent)
                    if safety_rating:
                        break
                    # 查找父元素的父元素
                    grandparent = parent.find_parent() if hasattr(parent, 'find_parent') else None
                    if grandparent:
                        safety_rating = parse_star_rating(grandparent)
                        if safety_rating:
                            break
        
        result["safety_rating_stars"] = safety_rating
        
        # 提取产品星级 (Product Rating)
        product_rating = None
        # 尝试多种选择器，包括查找包含"Product"的元素
        product_selectors = [
            soup.find(string=re.compile(r'Product', re.I)),
            soup.find(class_=re.compile(r'product.*rating|rating.*product', re.I)),
            soup.find('div', {'data-rating': re.compile(r'product', re.I)}),
            soup.find(string=re.compile(r'Product Rating', re.I)),
            soup.find('span', string=re.compile(r'Product', re.I)),
            soup.find('h2', string=re.compile(r'Product', re.I)),
            soup.find('h3', string=re.compile(r'Product', re.I)),
        ]
        for selector in product_selectors:
            if selector:
                # 查找父元素或兄弟元素中的数字
                if hasattr(selector, 'find_parent'):
                    parent = selector.find_parent()
                    if parent:
                        # 在父元素中查找数字（支持"7/7"格式）
                        product_rating = parse_star_rating(parent)
                        if product_rating:
                            break
                        # 查找父元素的兄弟元素
                        if hasattr(parent, 'find_next_sibling'):
                            sibling = parent.find_next_sibling()
                            if sibling:
                                product_rating = parse_star_rating(sibling)
                                if product_rating:
                                    break
                product_rating = parse_star_rating(selector)
                if product_rating:
                    break
        
        # 如果还没找到，尝试查找所有包含"Product"的元素
        if not product_rating:
            product_elements = soup.find_all(string=re.compile(r'Product', re.I))
            for elem in product_elements:
                parent = elem.find_parent() if hasattr(elem, 'find_parent') else None
                if parent:
                    product_rating = parse_star_rating(parent)
                    if product_rating:
                        break
                    grandparent = parent.find_parent() if hasattr(parent, 'find_parent') else None
                    if grandparent:
                        product_rating = parse_star_rating(grandparent)
                        if product_rating:
                            break
        
        result["product_rating_stars"] = product_rating
        
        # 提取Passenger Experience评分
        passenger_experience = None
        # 尝试多种选择器查找Passenger Experience
        experience_selectors = [
            soup.find(string=re.compile(r'Passenger.*Experience', re.I)),
            soup.find(class_=re.compile(r'passenger.*experience|experience.*passenger', re.I)),
            soup.find('span', string=re.compile(r'Passenger Experience', re.I)),
            soup.find('div', string=re.compile(r'Passenger Experience', re.I)),
            soup.find('h2', string=re.compile(r'Passenger', re.I)),
            soup.find('h3', string=re.compile(r'Passenger', re.I)),
        ]
        for selector in experience_selectors:
            if selector:
                # 查找父元素或兄弟元素中的评分
                if hasattr(selector, 'find_parent'):
                    parent = selector.find_parent()
                    if parent:
                        passenger_experience = parse_passenger_experience_rating(parent)
                        if passenger_experience:
                            break
                        # 查找父元素的兄弟元素
                        if hasattr(parent, 'find_next_sibling'):
                            sibling = parent.find_next_sibling()
                            if sibling:
                                passenger_experience = parse_passenger_experience_rating(sibling)
                                if passenger_experience:
                                    break
                passenger_experience = parse_passenger_experience_rating(selector)
                if passenger_experience:
                    break
        
        # 如果还没找到，尝试查找所有包含"Experience"或"Passenger"的元素
        if not passenger_experience:
            experience_elements = soup.find_all(string=re.compile(r'Passenger.*Experience|Experience|Passenger', re.I))
            for elem in experience_elements:
                parent = elem.find_parent() if hasattr(elem, 'find_parent') else None
                if parent:
                    passenger_experience = parse_passenger_experience_rating(parent)
                    if passenger_experience:
                        break
                    grandparent = parent.find_parent() if hasattr(parent, 'find_parent') else None
                    if grandparent:
                        passenger_experience = parse_passenger_experience_rating(grandparent)
                        if passenger_experience:
                            break
        
        result["passenger_experience_rating"] = passenger_experience
        
        # 标记为成功
        result["scrape_success"] = True
        logger.info(f"{airline_code}: 成功提取数据 - 安全评级: {safety_rating}, 产品评级: {product_rating}, 乘客体验: {passenger_experience}")
        
    except Exception as e:
        # 这里捕获的是解析HTML时的异常，请求异常已在重试逻辑中处理
        logger.error(f"{airline_code}: 解析异常 - {str(e)}", exc_info=True)
    
    return result


def collect_all_ratings(session: requests.Session, logger: logging.Logger) -> pd.DataFrame:
    """
    遍历所有目标航空公司，收集评级数据
    
    参数:
        session: requests会话对象
        logger: 日志记录器
    
    返回:
        包含所有航空公司评级数据的DataFrame
    """
    all_results = []
    total_airlines = len(AIRLINE_URLS)
    
    logger.info(f"开始采集 {total_airlines} 家航空公司的安全评级数据")
    
    for idx, (airline_code, airline_info) in enumerate(AIRLINE_URLS.items(), 1):
        logger.info(f"[{idx}/{total_airlines}] 处理航空公司: {airline_code}")
        
        # 爬取数据
        result = scrape_airline_safety(airline_code, airline_info, session, logger)
        all_results.append(result)
        
        # 随机延迟2-3秒（最后一个不需要延迟）
        if idx < total_airlines:
            delay = random.uniform(2, 3)
            logger.debug(f"等待 {delay:.1f} 秒...")
            time.sleep(delay)
    
    # 转换为DataFrame
    df = pd.DataFrame(all_results)
    
    # 统计成功/失败
    success_count = df["scrape_success"].sum()
    fail_count = len(df) - success_count
    
    logger.info(f"采集完成: 成功 {success_count}/{total_airlines}, 失败 {fail_count}/{total_airlines}")
    
    return df


def main():
    """
    主函数：执行完整采集流程
    """
    # 设置日志
    logger = setup_logging()
    
    logger.info("=" * 60)
    logger.info("航空公司安全评级数据采集器")
    logger.info("=" * 60)
    
    # 创建会话
    session = create_session()
    
    try:
        # 执行采集
        df = collect_all_ratings(session, logger)
        
        if df.empty:
            logger.warning("未采集到任何数据")
            return
        
        # 保存数据
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        output_dir = os.path.join(script_dir, *OUTPUT_DIR.split('/'))
        
        if not os.path.exists(output_dir):
            os.makedirs(output_dir)
            logger.info(f"创建输出目录: {output_dir}")
        
        output_file = os.path.join(output_dir, "safety_ratings_raw.csv")
        
        try:
            # 保存为UTF-8 with BOM格式（Excel兼容）
            df.to_csv(output_file, index=False, encoding='utf-8-sig')
            
            # 验证文件是否保存成功
            if os.path.exists(output_file):
                file_size = os.path.getsize(output_file)
                logger.info(f"数据已成功保存到: {output_file}")
                logger.info(f"文件大小: {file_size} 字节")
                logger.info(f"共 {len(df)} 条记录")
            else:
                logger.error(f"保存失败：文件不存在 - {output_file}")
                return
                
        except Exception as e:
            logger.error(f"保存数据时发生错误: {str(e)}", exc_info=True)
            return
        
        # 打印采集结果摘要
        logger.info("=" * 60)
        logger.info("采集结果摘要")
        logger.info("=" * 60)
        
        success_count = df["scrape_success"].sum()
        fail_count = len(df) - success_count
        
        logger.info(f"总航空公司数: {len(df)}")
        logger.info(f"成功采集: {success_count}")
        logger.info(f"采集失败: {fail_count}")
        
        if success_count > 0:
            logger.info("\n成功采集的数据:")
            success_df = df[df["scrape_success"] == True]
            for _, row in success_df.iterrows():
                logger.info(f"  {row['airline_code']} ({row['airline_name']}):")
                logger.info(f"    安全评级: {row['safety_rating_stars']}")
                logger.info(f"    产品评级: {row['product_rating_stars']}")
                logger.info(f"    乘客体验评分: {row['passenger_experience_rating']}")
        
        if fail_count > 0:
            logger.info("\n采集失败的航空公司:")
            fail_df = df[df["scrape_success"] == False]
            for _, row in fail_df.iterrows():
                logger.warning(f"  {row['airline_code']} ({row['airline_name']}): {row['scrape_url']}")
        
        logger.info("=" * 60)
        logger.info("采集任务完成！")
        
    except KeyboardInterrupt:
        logger.warning("用户中断采集")
    except Exception as e:
        logger.error(f"采集过程中发生错误: {str(e)}", exc_info=True)
    finally:
        session.close()


if __name__ == "__main__":
    main()

