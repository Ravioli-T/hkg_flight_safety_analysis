"""
Skytrax航空公司评论数据采集器
采集目标航空公司在 Skytrax (airlinequality.com) 的评论数据
数据源：https://www.airlinequality.com/

目标航空公司（7家）：
- 传统航空：CX (国泰航空), JL (日本航空), NH (全日空), HX (香港航空), MH (马来西亚航空)
- 廉航：UO (香港快运), MM (乐桃航空)
"""
import os
import sys
import re
import time
import random
import logging
from datetime import datetime
from typing import List, Dict, Optional
import pandas as pd
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
try:
    from tqdm import tqdm
    HAS_TQDM = True
except ImportError:
    HAS_TQDM = False

# 添加项目根目录到路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 目标URL配置（根据Skytrax实际URL）
# 根据采集器航空公司配置更新说明.md更新
SKYTRAX_BASE_URLS = {
    # 传统航空
    "CX": "https://www.airlinequality.com/airline-reviews/cathay-pacific-airways/",  # 国泰航空
    "JL": "https://www.airlinequality.com/airline-reviews/japan-airlines/",          # 日本航空
    "NH": "https://www.airlinequality.com/airline-reviews/ana-all-nippon-airways/",       # 全日空
    "HX": "https://www.airlinequality.com/airline-reviews/hong-kong-airlines/",      # 香港航空
    "MH": "https://www.airlinequality.com/airline-reviews/malaysia-airlines/",        # 马来西亚航空
    # 廉航
    "UO": "https://www.airlinequality.com/airline-reviews/hong-kong/",              # 香港快运
    "MM": "https://www.airlinequality.com/airline-reviews/peach-aviation/",          # 乐桃航空
}

# 数据输出目录
OUTPUT_DIR = "data/raw"
LOG_DIR = "logs"

# 请求超时时间（秒）
REQUEST_TIMEOUT = 30

# 随机 User-Agent 列表
USER_AGENTS = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0',
    'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15'
]

# 相关航线关键词（用于筛选）
RELEVANT_ROUTE_KEYWORDS = [
    'Hong Kong', 'HKG',
    'Tokyo', 'Narita', 'NRT', 'Haneda', 'HND',
    'Osaka', 'KIX', 'Kansai',
    'Sapporo', 'CTS',
    'Okinawa', 'OKA',
    'Fukuoka', 'FUK'
]

# 目标日期范围配置（2025年9-12月）
TARGET_DATE_START = datetime(2025, 9, 1)
TARGET_DATE_END = datetime(2025, 12, 31)


def setup_logging() -> logging.Logger:
    """
    配置日志系统
    """
    if not os.path.exists(LOG_DIR):
        os.makedirs(LOG_DIR)
    
    log_file = os.path.join(LOG_DIR, "skytrax_collection.log")
    
    # 配置日志格式
    log_format = '%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    date_format = '%Y-%m-%d %H:%M:%S'
    
    # 创建logger
    logger = logging.getLogger("skytrax_collector")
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
    
    # 随机选择 User-Agent
    session.headers.update({
        'User-Agent': random.choice(USER_AGENTS),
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


def parse_star_rating(stars_container) -> Optional[int]:
    """
    解析星级元素，查找 class="star fill" 的数量
    
    参数:
        stars_container: BeautifulSoup元素或包含星级信息的容器
    
    返回:
        1-5 整数，如果无法解析返回None
    """
    if stars_container is None:
        return None
    
    # 如果是字符串，尝试转换为BeautifulSoup元素
    if isinstance(stars_container, str):
        return None
    
    # 查找所有 class="star fill" 的元素
    filled_stars = stars_container.find_all(class_=re.compile(r'star.*fill|fill.*star', re.I))
    if filled_stars:
        return len(filled_stars)
    
    # 如果没找到，尝试查找其他可能的星级表示方式
    # 查找包含 "star" 类的元素
    star_elements = stars_container.find_all(class_=re.compile(r'star', re.I))
    if star_elements:
        # 计算 filled 或 active 的星星数量
        filled_count = 0
        for star in star_elements:
            star_class = star.get('class', [])
            star_class_str = ' '.join(star_class).lower()
            if 'fill' in star_class_str or 'filled' in star_class_str or 'active' in star_class_str:
                filled_count += 1
        if filled_count > 0:
            return filled_count
    
    # 尝试从文本中提取数字（1-5）
    text = stars_container.get_text(strip=True) if hasattr(stars_container, 'get_text') else str(stars_container)
    numbers = re.findall(r'\b([1-5])\b', text)
    if numbers:
        return int(numbers[0])
    
    return None


def get_page_url(base_url: str, page: int) -> str:
    """
    生成分页URL
    
    参数:
        base_url: 基础URL
        page: 页码（从1开始）
    
    返回:
        完整的分页URL
    """
    if page == 1:
        return base_url.rstrip('/')
    else:
        # 确保 base_url 以 / 结尾
        base = base_url.rstrip('/')
        return f"{base}/page/{page}/"


def verify_url(url: str, session: requests.Session, logger: logging.Logger) -> bool:
    """
    验证URL是否存在且可访问
    
    参数:
        url: 要验证的URL
        session: requests会话对象
        logger: 日志记录器
    
    返回:
        如果URL可访问返回True，否则返回False
    """
    try:
        response = session.head(url, timeout=REQUEST_TIMEOUT, allow_redirects=True)
        if response.status_code == 200:
            return True
        elif response.status_code == 404:
            logger.debug(f"URL不存在: {url}")
            return False
        else:
            # 尝试GET请求确认
            response = session.get(url, timeout=REQUEST_TIMEOUT)
            return response.status_code == 200
    except Exception as e:
        logger.debug(f"验证URL失败 {url}: {str(e)}")
        return False


def parse_date(date_str: str) -> Optional[datetime]:
    """
    解析日期字符串，返回datetime对象
    
    参数:
        date_str: 日期字符串（可能为各种格式）
    
    返回:
        datetime对象，如果无法解析返回None
    """
    if not date_str:
        return None
    
    date_str = date_str.strip()
    
    # 常见的日期格式
    date_formats = [
        '%Y-%m-%d',
        '%d %B %Y',
        '%B %d, %Y',
        '%d/%m/%Y',
        '%m/%d/%Y',
        '%Y/%m/%d',
        '%d-%m-%Y',
        '%m-%d-%Y',
        '%Y-%m-%d %H:%M:%S',
        '%d %b %Y',  # 如 "15 Sep 2025"
        '%b %d, %Y',  # 如 "Sep 15, 2025"
    ]
    
    for fmt in date_formats:
        try:
            dt = datetime.strptime(date_str, fmt)
            return dt
        except ValueError:
            continue
    
    # 如果所有格式都失败，尝试提取年份-月份-日期
    year_match = re.search(r'\b(20\d{2})\b', date_str)
    month_match = re.search(r'\b(0?[1-9]|1[0-2])\b', date_str)
    day_match = re.search(r'\b(0?[1-9]|[12][0-9]|3[01])\b', date_str)
    
    if year_match and month_match and day_match:
        year = int(year_match.group(1))
        month = int(month_match.group(1))
        day = int(day_match.group(1))
        try:
            dt = datetime(year, month, day)
            return dt
        except ValueError:
            pass
    
    return None


def is_date_in_target_range(date_obj: Optional[datetime]) -> bool:
    """
    检查日期是否在目标范围内（2025年9-12月）
    
    参数:
        date_obj: datetime对象
    
    返回:
        如果在目标范围内返回True，否则返回False
    """
    if date_obj is None:
        return False
    return TARGET_DATE_START <= date_obj <= TARGET_DATE_END


def get_review_date_for_sorting(review: Dict) -> datetime:
    """
    获取评论的日期用于排序（最新的在前）
    
    参数:
        review: 评论字典
    
    返回:
        datetime对象，如果无法解析则返回一个很早的日期（1900-01-01）
    """
    review_date_str = review.get('review_date')
    date_flown_str = review.get('date_flown')
    
    check_date_str = review_date_str if review_date_str else date_flown_str
    if check_date_str:
        date_obj = parse_date(check_date_str)
        if date_obj:
            return date_obj
    
    # 如果无法解析日期，返回一个很早的日期（这样会排在最后）
    return datetime(1900, 1, 1)


def scrape_review_page(
    url: str, 
    session: requests.Session, 
    logger: logging.Logger,
    filter_by_date: bool = True
) -> List[Dict]:
    """
    解析单页评论，提取每条评论的信息
    
    参数:
        url: 评论页面URL
        session: requests会话对象
        logger: 日志记录器
        filter_by_date: 是否按日期筛选（默认True，只保留目标日期范围内的评论）
    
    返回:
        评论列表，每个评论是一个字典
    """
    reviews = []
    
    try:
        # 随机延迟
        time.sleep(random.uniform(2, 4))
        
        # 发送请求
        response = session.get(url, timeout=REQUEST_TIMEOUT)
        
        if response.status_code == 404:
            logger.warning(f"页面不存在: {url}")
            return reviews
        
        if response.status_code != 200:
            logger.warning(f"页面 {url}: HTTP {response.status_code}")
            return reviews
        
        # 检查页面内容是否包含错误信息
        if "does not exist" in response.text.lower() or "page not found" in response.text.lower():
            logger.warning(f"页面不存在（内容检查）: {url}")
            return reviews
        
        # 解析HTML
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # 查找所有评论容器（根据 Skytrax 网站结构）
        # 常见的评论容器类名：review, review-item, review-card, article-review 等
        review_containers = soup.find_all(['article', 'div'], class_=re.compile(r'review|article', re.I))
        
        # 如果没找到，尝试查找其他可能的容器
        if not review_containers:
            # 尝试查找包含评分的元素
            rating_elements = soup.find_all(class_=re.compile(r'rating|score', re.I))
            if rating_elements:
                # 向上查找父容器
                for rating_elem in rating_elements:
                    parent = rating_elem.find_parent(['article', 'div'])
                    if parent and parent not in review_containers:
                        review_containers.append(parent)
        
        if not review_containers:
            logger.warning(f"页面 {url}: 未找到评论容器")
            return reviews
        
        logger.info(f"页面 {url}: 找到 {len(review_containers)} 个评论容器")
        
        # 解析每个评论
        for container in review_containers:
            try:
                review = {}
                
                # 提取总体评分 (overall_rating: 1-10)
                overall_rating = None
                rating_elem = container.find(class_=re.compile(r'rating|score|overall', re.I))
                if rating_elem:
                    rating_text = rating_elem.get_text(strip=True)
                    # 查找 1-10 的数字
                    rating_match = re.search(r'\b([1-9]|10)\b', rating_text)
                    if rating_match:
                        overall_rating = int(rating_match.group(1))
                review['overall_rating'] = overall_rating
                
                # 提取航线 (route)
                route = None
                route_elem = container.find(string=re.compile(r'route|flew.*from|to', re.I))
                if route_elem:
                    parent = route_elem.find_parent()
                    if parent:
                        route_text = parent.get_text(strip=True)
                        # 提取航线信息（如 "Hong Kong to Tokyo"）
                        route_match = re.search(r'(?:route|flew from|to)[:\s]+(.+?)(?:\.|$)', route_text, re.I)
                        if route_match:
                            route = route_match.group(1).strip()
                        else:
                            # 尝试查找包含城市名的文本
                            cities = re.findall(r'\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b', route_text)
                            if len(cities) >= 2:
                                route = ' to '.join(cities[:2])
                if not route:
                    # 尝试从标题或其他位置提取
                    title_elem = container.find(['h2', 'h3', 'h4', 'strong'])
                    if title_elem:
                        title_text = title_elem.get_text()
                        cities = re.findall(r'\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b', title_text)
                        if len(cities) >= 2:
                            route = ' to '.join(cities[:2])
                review['route'] = route
                
                # 提取舱位 (cabin_class)
                cabin_class = None
                cabin_elem = container.find(string=re.compile(r'economy|business|first|premium', re.I))
                if cabin_elem:
                    cabin_text = cabin_elem.get_text(strip=True).lower()
                    if 'first' in cabin_text:
                        cabin_class = 'First'
                    elif 'business' in cabin_text:
                        cabin_class = 'Business'
                    elif 'economy' in cabin_text or 'premium economy' in cabin_text:
                        cabin_class = 'Economy'
                review['cabin_class'] = cabin_class
                
                # 提取乘机日期 (date_flown)
                date_flown_dt = None
                date_flown_elem = container.find(string=re.compile(r'date.*flown|flown.*date|travelled|traveled', re.I))
                if date_flown_elem:
                    parent = date_flown_elem.find_parent()
                    if parent:
                        date_text = parent.get_text()
                        # 提取日期
                        date_flown_dt = parse_date(date_text)
                review['date_flown'] = date_flown_dt.strftime('%Y-%m-%d') if date_flown_dt else None
                
                # 提取评论日期 (review_date) - 优先使用评论日期进行筛选
                review_date_dt = None
                # 查找日期元素（通常在评论头部或底部）
                date_elem = container.find(class_=re.compile(r'date|time|published', re.I))
                if date_elem:
                    date_text = date_elem.get_text(strip=True)
                    review_date_dt = parse_date(date_text)
                if not review_date_dt:
                    # 尝试从时间戳或其他位置提取
                    time_elem = container.find('time')
                    if time_elem:
                        datetime_attr = time_elem.get('datetime')
                        if datetime_attr:
                            review_date_dt = parse_date(datetime_attr)
                
                # 如果评论日期为空，尝试使用乘机日期
                if not review_date_dt:
                    review_date_dt = date_flown_dt
                
                review['review_date'] = review_date_dt.strftime('%Y-%m-%d') if review_date_dt else None
                
                # 日期筛选：如果启用，只保留2025年9-12月的评论
                if filter_by_date:
                    # 优先使用评论日期，如果没有则使用乘机日期
                    check_date = review_date_dt if review_date_dt else date_flown_dt
                    if not is_date_in_target_range(check_date):
                        # 跳过不在目标日期范围内的评论
                        continue
                
                # 提取是否验证乘客 (verified)
                verified = False
                verified_elem = container.find(string=re.compile(r'verified|confirmed', re.I))
                if verified_elem:
                    verified = True
                # 也检查是否有验证徽章
                verified_badge = container.find(class_=re.compile(r'verified|check', re.I))
                if verified_badge:
                    verified = True
                review['verified'] = verified
                
                # 提取评分细项（1-5星）
                # seat_comfort: 座位舒适度
                seat_comfort = None
                seat_elem = container.find(string=re.compile(r'seat.*comfort|comfort.*seat', re.I))
                if seat_elem:
                    parent = seat_elem.find_parent()
                    if parent:
                        seat_comfort = parse_star_rating(parent)
                review['seat_comfort'] = seat_comfort
                
                # cabin_staff_service: 机组服务
                cabin_staff_service = None
                staff_elem = container.find(string=re.compile(r'cabin.*staff|staff.*service|crew.*service', re.I))
                if staff_elem:
                    parent = staff_elem.find_parent()
                    if parent:
                        cabin_staff_service = parse_star_rating(parent)
                review['cabin_staff_service'] = cabin_staff_service
                
                # food_beverages: 餐饮
                food_beverages = None
                food_elem = container.find(string=re.compile(r'food|beverage|meal|dining', re.I))
                if food_elem:
                    parent = food_elem.find_parent()
                    if parent:
                        food_beverages = parse_star_rating(parent)
                review['food_beverages'] = food_beverages
                
                # inflight_entertainment: 娱乐设施
                inflight_entertainment = None
                entertainment_elem = container.find(string=re.compile(r'entertainment|ife|in-flight.*entertainment', re.I))
                if entertainment_elem:
                    parent = entertainment_elem.find_parent()
                    if parent:
                        inflight_entertainment = parse_star_rating(parent)
                review['inflight_entertainment'] = inflight_entertainment
                
                # ground_service: 地面服务
                ground_service = None
                ground_elem = container.find(string=re.compile(r'ground.*service|check.*in|boarding', re.I))
                if ground_elem:
                    parent = ground_elem.find_parent()
                    if parent:
                        ground_service = parse_star_rating(parent)
                review['ground_service'] = ground_service
                
                # wifi_connectivity: WiFi连接
                wifi_connectivity = None
                wifi_elem = container.find(string=re.compile(r'wifi|wi-fi|connectivity|internet', re.I))
                if wifi_elem:
                    parent = wifi_elem.find_parent()
                    if parent:
                        wifi_connectivity = parse_star_rating(parent)
                review['wifi_connectivity'] = wifi_connectivity
                
                # value_for_money: 性价比
                value_for_money = None
                value_elem = container.find(string=re.compile(r'value.*money|money.*value|price|cost', re.I))
                if value_elem:
                    parent = value_elem.find_parent()
                    if parent:
                        value_for_money = parse_star_rating(parent)
                review['value_for_money'] = value_for_money
                
                # 提取评论标题 (review_title)
                review_title = None
                title_elem = container.find(['h2', 'h3', 'h4', 'strong', 'b'])
                if title_elem:
                    review_title = title_elem.get_text(strip=True)
                review['review_title'] = review_title
                
                # 提取评论正文 (review_text，限制500字符)
                review_text = None
                text_elem = container.find(class_=re.compile(r'text|content|review.*text|body', re.I))
                if text_elem:
                    review_text = text_elem.get_text(strip=True)
                else:
                    # 如果没有找到特定类，尝试获取所有段落文本
                    paragraphs = container.find_all('p')
                    if paragraphs:
                        review_text = ' '.join([p.get_text(strip=True) for p in paragraphs])
                
                if review_text:
                    # 限制500字符
                    review_text = review_text[:500]
                review['review_text'] = review_text
                
                # 提取机型 (aircraft_type)
                aircraft_type = None
                aircraft_elem = container.find(string=re.compile(r'aircraft|plane|airbus|boeing|a\d+|b\d+', re.I))
                if aircraft_elem:
                    aircraft_text = aircraft_elem.get_text()
                    # 提取机型代码（如 A320, B777）
                    aircraft_match = re.search(r'\b([AB]\d{3,4})\b', aircraft_text, re.I)
                    if aircraft_match:
                        aircraft_type = aircraft_match.group(1).upper()
                review['aircraft_type'] = aircraft_type
                
                # 提取旅客类型 (traveller_type)
                traveller_type = None
                traveller_elem = container.find(string=re.compile(r'solo|couple|family|business|leisure', re.I))
                if traveller_elem:
                    traveller_text = traveller_elem.get_text(strip=True).lower()
                    if 'solo' in traveller_text:
                        traveller_type = 'Solo'
                    elif 'couple' in traveller_text:
                        traveller_type = 'Couple'
                    elif 'family' in traveller_text:
                        traveller_type = 'Family'
                    elif 'business' in traveller_text:
                        traveller_type = 'Business'
                review['traveller_type'] = traveller_type
                
                # 提取是否推荐 (recommended)
                recommended = None
                recommend_elem = container.find(string=re.compile(r'recommend', re.I))
                if recommend_elem:
                    recommend_text = recommend_elem.get_text(strip=True).lower()
                    if 'yes' in recommend_text or 'would' in recommend_text:
                        recommended = 'yes'
                    elif 'no' in recommend_text or "wouldn't" in recommend_text:
                        recommended = 'no'
                review['recommended'] = recommended
                
                # 只添加有基本信息的评论（至少要有标题或正文）
                if review.get('review_title') or review.get('review_text'):
                    reviews.append(review)
                    
            except Exception as e:
                logger.debug(f"解析单个评论时出错: {str(e)}")
                continue
        
        logger.info(f"页面 {url}: 成功解析 {len(reviews)} 条评论")
        
    except requests.exceptions.RequestException as e:
        logger.error(f"页面 {url}: 请求失败 - {str(e)}")
    except Exception as e:
        logger.error(f"页面 {url}: 解析失败 - {str(e)}", exc_info=True)
    
    return reviews


def scrape_airline_reviews(
    airline_code: str,
    base_url: str,
    session: requests.Session,
    logger: logging.Logger,
    max_pages: int = 20,
    min_reviews: int = 10
) -> List[Dict]:
    """
    循环采集多页评论，优先采集2025年9-12月的评论
    如果目标日期范围内完全没有评论，则取最近的10条（不限制日期）
    如果目标日期范围内的评论不足10条，则补充到10条
    
    参数:
        airline_code: 航空公司代码
        base_url: 基础URL
        session: requests会话对象
        logger: 日志记录器
        max_pages: 最大采集页数（默认20页）
        min_reviews: 最少评论数（默认10条）
    
    返回:
        评论列表（优先目标日期范围内，不足时补充）
    """
    target_date_reviews = []  # 目标日期范围内的评论
    all_reviews_no_filter = []  # 所有评论（不筛选日期，用于补充）
    consecutive_failures = 0
    consecutive_no_target_date = 0  # 连续无目标日期评论的页数
    
    logger.info(f"开始采集 {airline_code} 的评论数据（目标日期：2025年9-12月，目标数量：{min_reviews}条，最多 {max_pages} 页）")
    
    # 第一阶段：优先采集目标日期范围内的评论
    for page in range(1, max_pages + 1):
        page_url = get_page_url(base_url, page)
        logger.info(f"[{airline_code}] 正在采集第 {page} 页（目标日期筛选）: {page_url}")
        
        try:
            # 先采集所有评论（不筛选日期），用于后续补充
            all_reviews_page = scrape_review_page(page_url, session, logger, filter_by_date=False)
            
            if not all_reviews_page:
                consecutive_failures += 1
                consecutive_no_target_date += 1
                logger.warning(f"[{airline_code}] 第 {page} 页无评论数据")
                
                # 如果连续3次失败，停止翻页
                if consecutive_failures >= 3:
                    logger.info(f"[{airline_code}] 连续 {consecutive_failures} 页无数据，停止采集")
                    break
            else:
                consecutive_failures = 0
                
                # 添加airline_code到每条记录
                for review in all_reviews_page:
                    review['airline_code'] = airline_code
                
                # 筛选目标日期范围内的评论
                target_reviews_page = []
                for review in all_reviews_page:
                    review_date_str = review.get('review_date')
                    date_flown_str = review.get('date_flown')
                    
                    # 检查日期是否在目标范围内
                    check_date_str = review_date_str if review_date_str else date_flown_str
                    if check_date_str:
                        check_date_dt = parse_date(check_date_str)
                        if is_date_in_target_range(check_date_dt):
                            target_reviews_page.append(review)
                
                # 保存所有评论（用于补充）
                all_reviews_no_filter.extend(all_reviews_page)
                
                if target_reviews_page:
                    consecutive_no_target_date = 0
                    target_date_reviews.extend(target_reviews_page)
                    logger.info(f"[{airline_code}] 第 {page} 页采集到 {len(target_reviews_page)} 条目标日期评论（总 {len(all_reviews_page)} 条）")
                    
                    # 如果已经达到目标数量，可以提前停止
                    if len(target_date_reviews) >= min_reviews:
                        logger.info(f"[{airline_code}] 已采集到 {len(target_date_reviews)} 条目标日期评论，达到目标数量")
                        break
                else:
                    consecutive_no_target_date += 1
                    logger.info(f"[{airline_code}] 第 {page} 页无目标日期范围内的评论（总 {len(all_reviews_page)} 条）")
                    
                    # 如果连续5页都没有目标日期范围内的评论，可能已经翻过了
                    if consecutive_no_target_date >= 5:
                        logger.info(f"[{airline_code}] 连续 {consecutive_no_target_date} 页无目标日期评论")
                        break
            
            # 每页间隔 2-3 秒
            if page < max_pages:
                delay = random.uniform(2, 3)
                time.sleep(delay)
                
        except Exception as e:
            consecutive_failures += 1
            consecutive_no_target_date += 1
            logger.error(f"[{airline_code}] 第 {page} 页采集失败: {str(e)}")
            
            # 如果连续3次失败，暂停30秒后重试
            if consecutive_failures >= 3:
                logger.warning(f"[{airline_code}] 连续 {consecutive_failures} 次失败，暂停30秒...")
                time.sleep(30)
                consecutive_failures = 0
    
    # 第二阶段：根据情况决定最终返回的评论列表
    final_reviews = []
    
    if len(target_date_reviews) == 0:
        # 情况1：目标日期范围内完全没有评论，取最近的10条（不限制日期）
        logger.warning(f"[{airline_code}] 目标日期范围内完全没有评论，取最近的 {min_reviews} 条评论")
        
        # 按日期排序（最新的在前）
        all_reviews_no_filter_sorted = sorted(
            all_reviews_no_filter,
            key=get_review_date_for_sorting,
            reverse=True
        )
        
        final_reviews = all_reviews_no_filter_sorted[:min_reviews]
        logger.info(f"[{airline_code}] 已选择最近的 {len(final_reviews)} 条评论")
        
    elif len(target_date_reviews) < min_reviews:
        # 情况2：目标日期范围内的评论不足10条，补充到10条
        logger.info(f"[{airline_code}] 目标日期范围内有 {len(target_date_reviews)} 条评论，不足 {min_reviews} 条，开始补充")
        
        # 先添加目标日期范围内的评论
        final_reviews = target_date_reviews.copy()
        
        # 找出不在目标日期范围内的评论，按日期排序（最新的在前）
        other_reviews = []
        # 使用更完整的key来去重：标题+日期+航空公司代码
        target_review_keys = {
            (r.get('review_title'), r.get('review_date'), r.get('airline_code'))
            for r in target_date_reviews
        }
        
        for review in all_reviews_no_filter:
            review_key = (
                review.get('review_title'), 
                review.get('review_date'),
                review.get('airline_code')
            )
            if review_key not in target_review_keys:
                other_reviews.append(review)
        
        # 按日期排序（最新的在前）
        other_reviews_sorted = sorted(
            other_reviews,
            key=get_review_date_for_sorting,
            reverse=True
        )
        
        # 补充到目标数量
        need_more = min_reviews - len(final_reviews)
        final_reviews.extend(other_reviews_sorted[:need_more])
        
        logger.info(f"[{airline_code}] 已补充到 {len(final_reviews)} 条评论（目标日期内 {len(target_date_reviews)} 条，补充 {len(final_reviews) - len(target_date_reviews)} 条）")
        
    else:
        # 情况3：目标日期范围内的评论已经足够（>=10条），按日期排序后返回最新的10条
        target_date_reviews_sorted = sorted(
            target_date_reviews,
            key=get_review_date_for_sorting,
            reverse=True
        )
        final_reviews = target_date_reviews_sorted[:min_reviews]
        logger.info(f"[{airline_code}] 目标日期范围内有 {len(target_date_reviews)} 条评论，已足够，返回最新的 {len(final_reviews)} 条")
    
    logger.info(f"[{airline_code}] 采集完成，最终返回 {len(final_reviews)} 条评论")
    return final_reviews


def filter_relevant_routes(reviews: List[Dict], logger: logging.Logger) -> List[Dict]:
    """
    优先保留包含相关关键词的航线评论
    
    参数:
        reviews: 评论列表
        logger: 日志记录器
    
    返回:
        筛选后的评论列表
    """
    if not reviews:
        return reviews
    
    relevant_reviews = []
    other_reviews = []
    
    for review in reviews:
        route = review.get('route', '')
        route_lower = route.lower() if route else ''
        
        # 检查是否包含相关关键词
        is_relevant = any(keyword.lower() in route_lower for keyword in RELEVANT_ROUTE_KEYWORDS)
        
        if is_relevant:
            relevant_reviews.append(review)
        else:
            other_reviews.append(review)
    
    # 如果筛选后数量太少（<10条），保留所有评论
    if len(relevant_reviews) < 10:
        logger.info(f"相关航线评论数量 ({len(relevant_reviews)}) 少于10条，保留所有评论")
        return reviews
    
    logger.info(f"筛选结果: 相关航线 {len(relevant_reviews)} 条，其他 {len(other_reviews)} 条")
    return relevant_reviews


def remove_duplicates(reviews: List[Dict], logger: logging.Logger) -> List[Dict]:
    """
    去除重复评论（基于 review_title + airline_code）
    
    参数:
        reviews: 评论列表
        logger: 日志记录器
    
    返回:
        去重后的评论列表
    """
    if not reviews:
        return reviews
    
    seen = set()
    unique_reviews = []
    duplicate_count = 0
    
    for review in reviews:
        title = review.get('review_title', '')
        airline_code = review.get('airline_code', '')
        key = (title, airline_code)
        
        if key not in seen:
            seen.add(key)
            unique_reviews.append(review)
        else:
            duplicate_count += 1
    
    if duplicate_count > 0:
        logger.info(f"去除 {duplicate_count} 条重复评论")
    
    return unique_reviews


def collect_all_reviews(session: requests.Session, logger: logging.Logger) -> pd.DataFrame:
    """
    遍历所有航空公司，汇总所有评论
    
    参数:
        session: requests会话对象
        logger: 日志记录器
    
    返回:
        包含所有评论的DataFrame
    """
    all_reviews = []
    total_airlines = len(SKYTRAX_BASE_URLS)
    
    logger.info(f"开始采集 {total_airlines} 家航空公司的评论数据")
    
    # 创建进度条
    if HAS_TQDM:
        airline_iterator = tqdm(SKYTRAX_BASE_URLS.items(), desc="采集进度", unit="航空公司")
    else:
        airline_iterator = SKYTRAX_BASE_URLS.items()
    
    for idx, (airline_code, base_url) in enumerate(airline_iterator, 1):
        logger.info(f"[{idx}/{total_airlines}] 处理航空公司: {airline_code}")
        
        # 验证URL是否有效
        if not verify_url(base_url, session, logger):
            logger.warning(f"[{airline_code}] URL无效，跳过: {base_url}")
            continue
        
        try:
            # 由于需要按日期筛选，增加采集页数以确保覆盖足够的时间范围
            # 从最新页开始往前翻，直到找到足够的2025年9-12月评论
            max_pages = 20  # 增加到20页以确保能找到足够的评论
            
            # 采集评论（已自动筛选为2025年9-12月）
            reviews = scrape_airline_reviews(
                airline_code=airline_code,
                base_url=base_url,
                session=session,
                logger=logger,
                max_pages=max_pages
            )
            
            if reviews:
                all_reviews.extend(reviews)
                logger.info(f"[{airline_code}] 采集到 {len(reviews)} 条评论")
            else:
                logger.warning(f"[{airline_code}] 未采集到评论")
            
            # 航空公司之间延迟
            if idx < total_airlines:
                delay = random.uniform(3, 5)
                time.sleep(delay)
                
        except Exception as e:
            logger.error(f"[{airline_code}] 采集失败: {str(e)}", exc_info=True)
            continue
    
    if not all_reviews:
        logger.warning("未采集到任何评论数据")
        return pd.DataFrame()
    
    # 去重
    logger.info(f"去重前: {len(all_reviews)} 条评论")
    all_reviews = remove_duplicates(all_reviews, logger)
    logger.info(f"去重后: {len(all_reviews)} 条评论")
    
    # 筛选相关航线
    all_reviews = filter_relevant_routes(all_reviews, logger)
    logger.info(f"筛选后: {len(all_reviews)} 条评论")
    
    # 添加采集时间戳
    scrape_timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for review in all_reviews:
        review['scrape_timestamp'] = scrape_timestamp
    
    # 转换为DataFrame
    df = pd.DataFrame(all_reviews)
    
    # 确保所有字段都存在（填充缺失值）
    expected_columns = [
        'airline_code', 'overall_rating', 'route', 'cabin_class',
        'date_flown', 'review_date', 'verified',
        'seat_comfort', 'cabin_staff_service', 'food_beverages',
        'inflight_entertainment', 'ground_service', 'wifi_connectivity',
        'value_for_money', 'review_title', 'review_text',
        'aircraft_type', 'traveller_type', 'recommended', 'scrape_timestamp'
    ]
    
    for col in expected_columns:
        if col not in df.columns:
            df[col] = None
    
    # 重新排列列顺序
    df = df[expected_columns]
    
    logger.info(f"采集完成！共 {len(df)} 条评论")
    return df


def main():
    """
    主函数：执行完整采集流程
    """
    # 设置日志
    logger = setup_logging()
    
    logger.info("=" * 60)
    logger.info("Skytrax航空公司评论数据采集器")
    logger.info(f"目标日期范围：{TARGET_DATE_START.strftime('%Y-%m-%d')} 至 {TARGET_DATE_END.strftime('%Y-%m-%d')}")
    logger.info("=" * 60)
    
    # 创建会话
    session = create_session()
    
    try:
        # 执行采集
        df = collect_all_reviews(session, logger)
        
        if df.empty:
            logger.warning("未采集到任何数据")
            return
        
        # 保存数据
        script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        output_dir = os.path.join(script_dir, *OUTPUT_DIR.split('/'))
        
        if not os.path.exists(output_dir):
            os.makedirs(output_dir)
            logger.info(f"创建输出目录: {output_dir}")
        
        output_file = os.path.join(output_dir, "comfort_reviews_raw.csv")
        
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
        
        # 打印统计信息
        logger.info("=" * 60)
        logger.info("采集统计信息")
        logger.info(f"目标日期范围：{TARGET_DATE_START.strftime('%Y-%m-%d')} 至 {TARGET_DATE_END.strftime('%Y-%m-%d')}")
        logger.info("=" * 60)
        
        logger.info(f"总评论数（2025年9-12月）: {len(df)}")
        
        # 每个航司的评论数量
        if 'airline_code' in df.columns:
            airline_counts = df['airline_code'].value_counts()
            logger.info("\n各航空公司评论数量:")
            for airline_code, count in airline_counts.items():
                logger.info(f"  {airline_code}: {count} 条")
        
        # 平均评分
        if 'overall_rating' in df.columns:
            avg_rating = df['overall_rating'].mean()
            logger.info(f"\n平均总体评分: {avg_rating:.2f}")
            
            # 各航司平均评分
            if 'airline_code' in df.columns:
                logger.info("\n各航空公司平均评分:")
                airline_ratings = df.groupby('airline_code')['overall_rating'].mean()
                for airline_code, rating in airline_ratings.items():
                    logger.info(f"  {airline_code}: {rating:.2f}")
        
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

