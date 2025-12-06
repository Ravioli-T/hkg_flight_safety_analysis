"""
配置文件
包含API密钥、航空公司列表、机场列表等配置信息
"""
import os
from dotenv import load_dotenv
import logging

# 加载环境变量
load_dotenv()

# API密钥配置
AVIATIONSTACK_API_KEY = os.getenv('AVIATIONSTACK_API_KEY', '')

# 目标航空公司列表
AIRLINES = {
    # 传统航空
    'CX': '国泰航空',
    'JL': '日本航空',
    'NH': '全日空',
    'HX': '香港航空',
    'MH': '马来西亚航空',
    # 廉航
    'UO': '香港快运',
    'MM': '乐桃航空'
}

# 目标机场列表
AIRPORTS = ['HKG', 'NRT', 'HND', 'KIX', 'CTS', 'OKA', 'FUK']

# 机场坐标字典（用于天气API）
AIRPORT_COORDINATES = {
    'HKG': {'lat': 22.3080, 'lon': 113.9185, 'name': '香港国际机场'},
    'NRT': {'lat': 35.7647, 'lon': 140.3863, 'name': '成田国际机场'},
    'HND': {'lat': 35.5494, 'lon': 139.7798, 'name': '羽田机场'},
    'KIX': {'lat': 34.4273, 'lon': 135.2441, 'name': '关西国际机场'},
    'CTS': {'lat': 42.7752, 'lon': 141.6923, 'name': '新千岁机场'},
    'OKA': {'lat': 26.1958, 'lon': 127.6456, 'name': '那霸机场'},
    'FUK': {'lat': 33.5859, 'lon': 130.4510, 'name': '福冈机场'}
}

# 日志配置
def setup_logging(log_level=logging.INFO):
    """
    配置日志系统
    """
    log_dir = 'logs'
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
    
    log_file = os.path.join(log_dir, 'flight_safety_analysis.log')
    
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_file, encoding='utf-8'),
            logging.StreamHandler()
        ]
    )
    
    return logging.getLogger(__name__)

