"""
数据清洗脚本 - AirRoute Advisor
清洗原始数据并适配MySQL存储和前端查询需求
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path
import re

# ==================== 配置 ====================

# 目标航空公司
TARGET_AIRLINES = {
    # 传统航空 (full_service)
    "CX": {"en": "Cathay Pacific", "zh": "国泰航空", "type": "full_service"},
    "JL": {"en": "Japan Airlines", "zh": "日本航空", "type": "full_service"},
    "NH": {"en": "All Nippon Airways", "zh": "全日空", "type": "full_service"},
    "HX": {"en": "Hong Kong Airlines", "zh": "香港航空", "type": "full_service"},
    "MH": {"en": "Malaysia Airlines", "zh": "马来西亚航空", "type": "full_service"},
    # 廉价航空 (low_cost)
    "UO": {"en": "HK Express", "zh": "香港快运", "type": "low_cost"},
    "MM": {"en": "Peach Aviation", "zh": "乐桃航空", "type": "low_cost"},
}

# 目标机场
TARGET_AIRPORTS = {
    "HKG": {"en": "Hong Kong International", "zh": "香港国际机场", "city": "香港"},
    "NRT": {"en": "Tokyo Narita", "zh": "东京成田", "city": "东京"},
    "HND": {"en": "Tokyo Haneda", "zh": "东京羽田", "city": "东京"},
    "KIX": {"en": "Osaka Kansai", "zh": "大阪关西", "city": "大阪"},
    "CTS": {"en": "Sapporo New Chitose", "zh": "札幌新千岁", "city": "札幌"},
    "OKA": {"en": "Okinawa Naha", "zh": "冲绳那霸", "city": "冲绳"},
    "FUK": {"en": "Fukuoka", "zh": "福冈", "city": "福冈"},
}

# 备用安全数据
BACKUP_SAFETY = {
    "CX": {"safety": 7, "product": 7, "experience": 8.5},
    "JL": {"safety": 7, "product": 7, "experience": 8.8},
    "NH": {"safety": 7, "product": 7, "experience": 8.7},
    "HX": {"safety": 6, "product": 5, "experience": 6.5},
    "MH": {"safety": 6, "product": 6, "experience": 7.2},
    "UO": {"safety": 7, "product": 5, "experience": 6.8},
    "MM": {"safety": 7, "product": 5, "experience": 7.5},
}

# 天气代码映射
WEATHER_DESC = {
    0: "晴", 1: "少云", 2: "多云", 3: "阴",
    45: "雾", 48: "冻雾",
    51: "小雨", 53: "中雨", 55: "大雨",
    61: "小雨", 63: "中雨", 65: "大雨",
    71: "小雪", 73: "中雪", 75: "大雪",
    80: "阵雨", 81: "强阵雨", 82: "暴雨",
    95: "雷暴", 96: "雷暴冰雹", 99: "强雷暴"
}

# 路径配置
RAW_DATA_DIR = Path("data/raw")
CLEANED_DATA_DIR = Path("data/cleaned")
SQL_DIR = Path("data")

# 确保输出目录存在
CLEANED_DATA_DIR.mkdir(parents=True, exist_ok=True)

# ==================== 辅助函数 ====================

def parse_time(time_str):
    """解析时间字符串为 TIME 格式 (HH:MM:SS)"""
    if pd.isna(time_str) or time_str == '':
        return None
    time_str = str(time_str).strip()
    # 处理 HH:MM 格式
    if ':' in time_str:
        parts = time_str.split(':')
        if len(parts) >= 2:
            hour = parts[0].zfill(2)
            minute = parts[1].zfill(2)
            return f"{hour}:{minute}:00"
    return None

def parse_status(status_str):
    """解析status字段，返回 (actual_time, flight_status)"""
    if pd.isna(status_str) or status_str == '':
        return None, "scheduled"
    
    status_str = str(status_str).strip()
    
    # "Dep 01:05" → actual_time="01:05:00", status="departed"
    if status_str.startswith("Dep "):
        time_part = status_str.replace("Dep ", "").strip()
        actual_time = parse_time(time_part)
        return actual_time, "departed"
    
    # "Cancelled" → actual_time=NULL, status="cancelled"
    if "Cancelled" in status_str or "cancelled" in status_str.lower():
        return None, "cancelled"
    
    # 其他 → status="scheduled"
    return None, "scheduled"

def calculate_delay_minutes(scheduled_time, actual_time):
    """计算延误分钟数（负值表示提前）"""
    if pd.isna(scheduled_time) or pd.isna(actual_time):
        return None
    
    try:
        sched = str(scheduled_time).strip()
        actual = str(actual_time).strip()
        
        # 解析时间
        sched_parts = sched.split(':')
        actual_parts = actual.split(':')
        
        if len(sched_parts) >= 2 and len(actual_parts) >= 2:
            sched_minutes = int(sched_parts[0]) * 60 + int(sched_parts[1])
            actual_minutes = int(actual_parts[0]) * 60 + int(actual_parts[1])
            
            # 计算时间差
            diff_minutes = actual_minutes - sched_minutes
            
            # 如果实际时间小于计划时间，可能是提前起飞或跨天延误
            # 如果差值小于-12小时（-720分钟），认为是跨天延误
            # 否则认为是提前起飞（负值）
            if diff_minutes < -720:
                # 跨天延误
                actual_minutes += 24 * 60
                return actual_minutes - sched_minutes
            else:
                # 提前起飞或正常延误
                return diff_minutes
    except:
        pass
    
    return None

def calc_safety_risk(row):
    """计算安全风险等级 (1-5)"""
    risk = 1
    code = row.get('weather_code')
    
    if pd.notna(code):
        code = int(float(code))
        if code >= 95:
            risk = max(risk, 5)
        elif code >= 80:
            risk = max(risk, 3)
        elif code >= 61:
            risk = max(risk, 3)
        elif code >= 45:
            risk = max(risk, 3)
    
    gust = row.get('wind_gust') or 0
    if pd.notna(gust):
        gust = float(gust)
        if gust > 60:
            risk = max(risk, 5)
        elif gust > 45:
            risk = max(risk, 4)
        elif gust > 30:
            risk = max(risk, 3)
    
    vis = row.get('visibility')
    if pd.notna(vis):
        vis = float(vis)
        if vis < 1000:
            risk = max(risk, 5)
        elif vis < 3000:
            risk = max(risk, 4)
        elif vis < 5000:
            risk = max(risk, 3)
    
    return risk

def calc_comfort_risk(row):
    """计算舒适度风险等级 (1-5)"""
    risk = 1
    code = row.get('weather_code')
    
    if pd.notna(code):
        code = int(float(code))
        if code >= 95:
            risk = max(risk, 5)
        elif code >= 80:
            risk = max(risk, 4)
    
    gust = row.get('wind_gust') or 0
    if pd.notna(gust):
        gust = float(gust)
        if gust > 50:
            risk = max(risk, 5)
        elif gust > 35:
            risk = max(risk, 4)
        elif gust > 25:
            risk = max(risk, 3)
    
    precip = row.get('precipitation') or 0
    if pd.notna(precip):
        precip = float(precip)
        if precip > 15:
            risk = max(risk, 4)
        elif precip > 10:
            risk = max(risk, 3)
    
    return risk

def get_risk_level(safety_risk, comfort_risk):
    """根据风险等级返回风险级别"""
    max_risk = max(safety_risk, comfort_risk)
    if max_risk <= 2:
        return "Low"
    elif max_risk <= 3:
        return "Medium"
    else:
        return "High"

# ==================== 数据清洗函数 ====================

def generate_airlines_csv():
    """生成 airlines.csv"""
    print("生成 airlines.csv...")
    airlines_list = []
    for code, info in TARGET_AIRLINES.items():
        airlines_list.append({
            "airline_code": code,
            "airline_name_en": info["en"],
            "airline_name_zh": info["zh"],
            "airline_type": info["type"]
        })
    df = pd.DataFrame(airlines_list)
    print(f"  生成完成: {len(df)} 条记录")
    return df

def generate_airports_csv():
    """生成 airports.csv"""
    print("生成 airports.csv...")
    airports_list = []
    for code, info in TARGET_AIRPORTS.items():
        airports_list.append({
            "airport_code": code,
            "airport_name_en": info["en"],
            "airport_name_zh": info["zh"],
            "city_zh": info["city"]
        })
    df = pd.DataFrame(airports_list)
    print(f"  生成完成: {len(df)} 条记录")
    return df

def clean_flights(df):
    """清洗航班数据"""
    print("清洗航班数据...")
    df = df.copy()
    
    # 1. 筛选目标航空公司
    initial_count = len(df)
    df['airline_code'] = df['airline_code'].astype(str).str.strip().str.upper()
    df = df[df['airline_code'].isin(TARGET_AIRLINES.keys())]
    print(f"  航空公司筛选: {initial_count} -> {len(df)} 条记录")
    
    # 2. 筛选目标机场（目的地）
    initial_dest_count = len(df)
    df['destination'] = df['destination'].astype(str).str.strip().str.upper()
    df = df[df['destination'].isin(TARGET_AIRPORTS.keys())]
    print(f"  目的地筛选: {initial_dest_count} -> {len(df)} 条记录")
    
    # 3. date → flight_date (DATE格式)
    df['flight_date'] = pd.to_datetime(df['date'], errors='coerce').dt.date
    df = df[df['flight_date'].notna()]
    
    # 4. flight_number: 去空格
    df['flight_number'] = df['flight_number'].astype(str).str.strip()
    
    # 5. destination → destination_code
    df['destination_code'] = df['destination']
    
    # 6. scheduled_time: TIME格式
    df['scheduled_time'] = df['scheduled_time'].apply(parse_time)
    
    # 7. 解析status字段
    status_results = df['status'].apply(parse_status)
    df['actual_time'] = status_results.apply(lambda x: x[0])
    df['flight_status'] = status_results.apply(lambda x: x[1])
    
    # 8. terminal, gate: NULL处理，转换为字符串
    def clean_terminal_gate(value):
        if pd.isna(value) or value == '':
            return None
        value_str = str(value).strip()
        if value_str.lower() in ['nan', 'none', '']:
            return None
        return value_str
    
    df['terminal'] = df['terminal'].apply(clean_terminal_gate)
    df['gate'] = df['gate'].apply(clean_terminal_gate)
    
    # 9. 计算 departure_hour
    def extract_hour(time_str):
        if pd.isna(time_str) or time_str is None:
            return None
        try:
            return int(str(time_str).split(':')[0])
        except:
            return None
    df['departure_hour'] = df['scheduled_time'].apply(extract_hour)
    
    # 10. 计算 day_of_week (0-6, 周一=0)
    df['day_of_week'] = df['flight_date'].apply(lambda x: x.weekday() if pd.notna(x) else None)
    
    # 11. 计算 is_weekend (0/1)
    df['is_weekend'] = df['day_of_week'].apply(lambda x: 1 if x in [5, 6] else 0 if pd.notna(x) else None)
    
    # 12. 计算 delay_minutes
    df['delay_minutes'] = df.apply(
        lambda row: calculate_delay_minutes(row['scheduled_time'], row['actual_time']), 
        axis=1
    )
    
    # 13. 去重: (flight_date, flight_number)
    initial_count = len(df)
    df = df.drop_duplicates(subset=['flight_date', 'flight_number'], keep='first')
    print(f"  去重: {initial_count} -> {len(df)} 条记录")
    
    # 14. 选择需要的列
    columns = [
        'flight_date', 'flight_number', 'airline_code', 'destination_code',
        'destination_name', 'scheduled_time', 'actual_time', 'flight_status',
        'departure_hour', 'day_of_week', 'is_weekend', 'delay_minutes',
        'terminal', 'gate'
    ]
    
    df_cleaned = df[[col for col in columns if col in df.columns]].copy()
    
    # 确保 terminal 和 gate 为字符串类型
    if 'terminal' in df_cleaned.columns:
        df_cleaned['terminal'] = df_cleaned['terminal'].astype('object')
    if 'gate' in df_cleaned.columns:
        df_cleaned['gate'] = df_cleaned['gate'].astype('object')
    
    print(f"  清洗完成: {len(df_cleaned)} 条记录")
    return df_cleaned

def clean_safety(df):
    """清洗安全评级数据"""
    print("清洗安全评级数据...")
    df = df.copy()
    
    # 1. 筛选目标航空公司
    initial_count = len(df)
    df['airline_code'] = df['airline_code'].astype(str).str.strip().str.upper()
    df = df[df['airline_code'].isin(TARGET_AIRLINES.keys())]
    print(f"  航空公司筛选: {initial_count} -> {len(df)} 条记录")
    
    # 2. 校验 safety_rating_stars (1-7)
    def validate_stars(value):
        if pd.isna(value) or value == '':
            return None
        try:
            val = int(float(value))
            if 1 <= val <= 7:
                return val
            return None
        except:
            return None
    
    df['safety_stars'] = df['safety_rating_stars'].apply(validate_stars)
    df['product_stars'] = df['product_rating_stars'].apply(validate_stars)
    
    # 3. 校验 passenger_experience_rating (0-10)
    def validate_experience(value):
        if pd.isna(value) or value == '':
            return None
        try:
            val = float(value)
            if 0 <= val <= 10:
                return round(val, 1)
            return None
        except:
            return None
    
    df['experience_rating'] = df['passenger_experience_rating'].apply(validate_experience)
    
    # 4. 使用备用数据填充缺失值
    for idx, row in df.iterrows():
        code = row['airline_code']
        if code in BACKUP_SAFETY:
            backup = BACKUP_SAFETY[code]
            if pd.isna(row['safety_stars']):
                df.at[idx, 'safety_stars'] = backup['safety']
            if pd.isna(row['product_stars']):
                df.at[idx, 'product_stars'] = backup['product']
            if pd.isna(row['experience_rating']):
                df.at[idx, 'experience_rating'] = backup['experience']
    
    # 5. 计算 safety_score 和 product_score
    df['safety_score'] = df['safety_stars'].apply(
        lambda x: round((x / 7 * 100), 1) if pd.notna(x) else None
    )
    df['product_score'] = df['product_stars'].apply(
        lambda x: round((x / 7 * 100), 1) if pd.notna(x) else None
    )
    
    # 6. 选择需要的列
    columns = [
        'airline_code', 'safety_stars', 'product_stars', 
        'experience_rating', 'safety_score', 'product_score'
    ]
    
    df_cleaned = df[[col for col in columns if col in df.columns]].copy()
    
    print(f"  清洗完成: {len(df_cleaned)} 条记录")
    return df_cleaned

def clean_comfort(df):
    """清洗舒适度评价数据"""
    print("清洗舒适度评价数据...")
    df = df.copy()
    
    # 1. 筛选目标航空公司
    initial_count = len(df)
    df['airline_code'] = df['airline_code'].astype(str).str.strip().str.upper()
    df = df[df['airline_code'].isin(TARGET_AIRLINES.keys())]
    print(f"  航空公司筛选: {initial_count} -> {len(df)} 条记录")
    
    # 2. 删除 overall_rating 为空的记录
    initial_count = len(df)
    df = df[df['overall_rating'].notna()]
    print(f"  删除无评分记录: {initial_count} -> {len(df)} 条记录")
    
    # 3. 校验 overall_rating (0-10)
    def validate_rating(value, min_val=0, max_val=10):
        if pd.isna(value) or value == '':
            return None
        try:
            val = float(value)
            if min_val <= val <= max_val:
                return round(val, 1)
            return None
        except:
            return None
    
    df['overall_rating'] = df['overall_rating'].apply(lambda x: validate_rating(x, 0, 10))
    
    # 4. 校验各细项评分 (1-5)
    rating_mapping = {
        'seat_comfort': 'seat_comfort',
        'cabin_staff_service': 'staff_service',
        'food_beverages': 'food_rating',
        'inflight_entertainment': 'entertainment',
        'ground_service': 'ground_service',
        'wifi_connectivity': 'wifi_rating',
        'value_for_money': 'value_rating'
    }
    
    for old_col, new_col in rating_mapping.items():
        if old_col in df.columns:
            df[new_col] = df[old_col].apply(lambda x: validate_rating(x, 1, 5))
    
    # 5. cabin_class 标准化
    def standardize_cabin_class(value):
        if pd.isna(value) or value == '':
            return 'Unknown'
        value_str = str(value).strip().lower()
        if 'first' in value_str:
            return 'First'
        elif 'business' in value_str or 'biz' in value_str:
            return 'Business'
        elif 'premium' in value_str:
            return 'Premium Economy'
        elif 'economy' in value_str or 'eco' in value_str:
            return 'Economy'
        else:
            return 'Unknown'
    
    df['cabin_class'] = df['cabin_class'].apply(standardize_cabin_class)
    
    # 6. traveller_type 标准化
    def standardize_traveller_type(value):
        if pd.isna(value) or value == '':
            return None
        value_str = str(value).strip()
        valid_types = ['Business', 'Couple Leisure', 'Family Leisure', 'Solo Leisure']
        if value_str in valid_types:
            return value_str
        return 'Other'
    
    df['traveller_type'] = df['traveller_type'].apply(standardize_traveller_type)
    
    # 7. route: 清理
    df['route'] = df['route'].astype(str).str.strip().replace('nan', None)
    df['route'] = df['route'].apply(lambda x: x[:100] if pd.notna(x) and len(x) > 100 else x)
    
    # 8. review_date, date_flown: DATE格式
    df['review_date'] = pd.to_datetime(df['review_date'], errors='coerce').dt.date
    df['date_flown'] = pd.to_datetime(df['date_flown'], errors='coerce').dt.date
    
    # 9. verified → is_verified (0/1)
    def convert_verified(value):
        if pd.isna(value) or value == '':
            return None
        value_str = str(value).lower().strip()
        if value_str in ['true', '1', 'yes', 'y']:
            return 1
        elif value_str in ['false', '0', 'no', 'n']:
            return 0
        return None
    
    df['is_verified'] = df['verified'].apply(convert_verified)
    
    # 10. recommended → is_recommended (0/1/NULL)
    def convert_recommended(value):
        if pd.isna(value) or value == '':
            return None
        value_str = str(value).lower().strip()
        if value_str in ['yes', 'true', '1', 'y']:
            return 1
        elif value_str in ['no', 'false', '0', 'n']:
            return 0
        return None
    
    df['is_recommended'] = df['recommended'].apply(convert_recommended)
    
    # 11. review_title: 截100字符
    df['review_title'] = df['review_title'].astype(str).str.strip()
    df['review_title'] = df['review_title'].apply(lambda x: x[:100] if pd.notna(x) and len(x) > 100 else x)
    df['review_title'] = df['review_title'].replace('nan', None)
    
    # 12. review_text: 截500字符
    def clean_review_text(text):
        if pd.isna(text) or text == '':
            return None
        text_str = str(text).strip()
        # 去除换行符
        text_str = re.sub(r'\n+', ' ', text_str)
        text_str = re.sub(r'\r+', ' ', text_str)
        # 截断500字符
        if len(text_str) > 500:
            text_str = text_str[:500]
        return text_str.strip()
    
    df['review_text'] = df['review_text'].apply(clean_review_text)
    
    # 13. aircraft_type: 保留
    df['aircraft_type'] = df['aircraft_type'].astype(str).str.strip().replace('nan', None)
    df['aircraft_type'] = df['aircraft_type'].apply(lambda x: x[:20] if pd.notna(x) and len(x) > 20 else x)
    
    # 14. 选择需要的列
    columns = [
        'airline_code', 'overall_rating', 'seat_comfort', 'staff_service',
        'food_rating', 'entertainment', 'ground_service', 'wifi_rating',
        'value_rating', 'cabin_class', 'traveller_type', 'aircraft_type',
        'route', 'review_date', 'date_flown', 'is_verified', 'is_recommended',
        'review_title', 'review_text'
    ]
    
    df_cleaned = df[[col for col in columns if col in df.columns]].copy()
    
    print(f"  清洗完成: {len(df_cleaned)} 条记录")
    return df_cleaned

def clean_weather(df):
    """清洗天气数据"""
    print("清洗天气数据...")
    df = df.copy()
    
    # 1. 筛选目标机场
    initial_count = len(df)
    df['airport_code'] = df['airport_code'].astype(str).str.strip().str.upper()
    df = df[df['airport_code'].isin(TARGET_AIRPORTS.keys())]
    print(f"  机场筛选: {initial_count} -> {len(df)} 条记录")
    
    # 2. date → weather_date (DATE格式)
    df['weather_date'] = pd.to_datetime(df['date'], errors='coerce').dt.date
    df = df[df['weather_date'].notna()]
    
    # 3. 温度字段: DECIMAL(4,1)
    df['avg_temp'] = pd.to_numeric(df['avg_temperature'], errors='coerce').round(1)
    df['max_temp'] = pd.to_numeric(df['max_temperature'], errors='coerce').round(1)
    df['min_temp'] = pd.to_numeric(df['min_temperature'], errors='coerce').round(1)
    
    # 4. total_precipitation → precipitation: DECIMAL(5,1)
    df['precipitation'] = pd.to_numeric(df['total_precipitation'], errors='coerce').round(1)
    
    # 5. avg_wind_speed → wind_speed: INT
    df['wind_speed'] = pd.to_numeric(df['avg_wind_speed'], errors='coerce').round(0).astype('Int64')
    
    # 6. max_wind_gust → wind_gust: INT
    df['wind_gust'] = pd.to_numeric(df['max_wind_gust'], errors='coerce').round(0).astype('Int64')
    
    # 7. min_visibility → visibility: INT
    df['visibility'] = pd.to_numeric(df['min_visibility'], errors='coerce').round(0).astype('Int64')
    
    # 8. worst_weather_code → weather_code
    df['weather_code'] = pd.to_numeric(df['worst_weather_code'], errors='coerce').astype('Int64')
    
    # 9. avg_risk_score → risk_score_raw: DECIMAL(3,2)
    df['risk_score_raw'] = pd.to_numeric(df['avg_risk_score'], errors='coerce').round(2)
    
    # 10. 计算 weather_desc
    def get_weather_desc(code):
        if pd.isna(code):
            return None
        try:
            code_val = int(float(code))
            return WEATHER_DESC.get(code_val, "未知")
        except:
            return None
    
    df['weather_desc'] = df['weather_code'].apply(get_weather_desc)
    
    # 11. 计算 safety_risk
    df['safety_risk'] = df.apply(calc_safety_risk, axis=1)
    
    # 12. 计算 comfort_risk
    df['comfort_risk'] = df.apply(calc_comfort_risk, axis=1)
    
    # 13. 计算 risk_level
    df['risk_level'] = df.apply(
        lambda row: get_risk_level(row['safety_risk'], row['comfort_risk']), 
        axis=1
    )
    
    # 14. 选择需要的列
    columns = [
        'airport_code', 'weather_date', 'avg_temp', 'max_temp', 'min_temp',
        'precipitation', 'wind_speed', 'wind_gust', 'visibility',
        'weather_code', 'weather_desc', 'risk_score_raw',
        'safety_risk', 'comfort_risk', 'risk_level'
    ]
    
    df_cleaned = df[[col for col in columns if col in df.columns]].copy()
    
    print(f"  清洗完成: {len(df_cleaned)} 条记录")
    return df_cleaned

# ==================== 聚合函数 ====================

def aggregate_airline_summary(flights_df, safety_df, comfort_df):
    """生成 airline_summary.csv"""
    print("生成 airline_summary.csv...")
    
    summary_list = []
    
    for code, info in TARGET_AIRLINES.items():
        summary = {
            'airline_code': code,
            'airline_name_zh': info['zh'],
            'airline_type': info['type']
        }
        
        # 从 safety_ratings 获取数据
        safety_row = safety_df[safety_df['airline_code'] == code]
        if len(safety_row) > 0:
            summary['safety_stars'] = safety_row.iloc[0].get('safety_stars')
            summary['safety_score'] = safety_row.iloc[0].get('safety_score')
            summary['product_score'] = safety_row.iloc[0].get('product_score')
            summary['experience_rating'] = safety_row.iloc[0].get('experience_rating')
        else:
            summary['safety_stars'] = None
            summary['safety_score'] = None
            summary['product_score'] = None
            summary['experience_rating'] = None
        
        # 从 comfort_reviews 聚合数据
        comfort_rows = comfort_df[comfort_df['airline_code'] == code]
        if len(comfort_rows) > 0:
            summary['review_count'] = len(comfort_rows)
            summary['avg_overall'] = round(comfort_rows['overall_rating'].mean(), 1) if comfort_rows['overall_rating'].notna().any() else None
            summary['avg_seat'] = round(comfort_rows['seat_comfort'].mean(), 1) if 'seat_comfort' in comfort_rows.columns and comfort_rows['seat_comfort'].notna().any() else None
            summary['avg_staff'] = round(comfort_rows['staff_service'].mean(), 1) if 'staff_service' in comfort_rows.columns and comfort_rows['staff_service'].notna().any() else None
            summary['avg_food'] = round(comfort_rows['food_rating'].mean(), 1) if 'food_rating' in comfort_rows.columns and comfort_rows['food_rating'].notna().any() else None
            summary['avg_entertainment'] = round(comfort_rows['entertainment'].mean(), 1) if 'entertainment' in comfort_rows.columns and comfort_rows['entertainment'].notna().any() else None
            summary['avg_value'] = round(comfort_rows['value_rating'].mean(), 1) if 'value_rating' in comfort_rows.columns and comfort_rows['value_rating'].notna().any() else None
            
            # recommend_rate
            if 'is_recommended' in comfort_rows.columns:
                recommended_count = comfort_rows['is_recommended'].sum()
                total_recommended = comfort_rows['is_recommended'].notna().sum()
                summary['recommend_rate'] = round((recommended_count / total_recommended * 100), 1) if total_recommended > 0 else None
            else:
                summary['recommend_rate'] = None
        else:
            summary['review_count'] = 0
            summary['avg_overall'] = None
            summary['avg_seat'] = None
            summary['avg_staff'] = None
            summary['avg_food'] = None
            summary['avg_entertainment'] = None
            summary['avg_value'] = None
            summary['recommend_rate'] = None
        
        # 计算 comfort_score
        summary['comfort_score'] = round(summary['avg_overall'] * 10, 1) if summary['avg_overall'] else None
        
        # 从 flights 聚合数据
        flight_rows = flights_df[flights_df['airline_code'] == code]
        if len(flight_rows) > 0:
            summary['flight_count'] = len(flight_rows)
            destinations = flight_rows['destination_code'].dropna().unique()
            summary['destinations'] = ','.join(sorted(destinations)) if len(destinations) > 0 else None
        else:
            summary['flight_count'] = 0
            summary['destinations'] = None
        
        # 计算 composite_score
        safety_score = summary.get('safety_score') or 0
        comfort_score = summary.get('comfort_score') or 0
        
        # frequency_score = min(daily_avg_flights / 3 * 100, 100)
        # 计算日均航班数
        if summary['flight_count'] > 0 and len(flight_rows) > 0:
            date_range = (flight_rows['flight_date'].max() - flight_rows['flight_date'].min()).days + 1
            daily_avg_flights = summary['flight_count'] / date_range if date_range > 0 else 0
            frequency_score = min(daily_avg_flights / 3 * 100, 100)
        else:
            frequency_score = 0
        
        composite_score = (
            safety_score * 0.30 +
            comfort_score * 0.40 +
            frequency_score * 0.30
        )
        summary['composite_score'] = round(composite_score, 1)
        
        summary_list.append(summary)
    
    df_result = pd.DataFrame(summary_list)
    print(f"  生成完成: {len(df_result)} 条记录")
    return df_result

def aggregate_route_summary(flights_df, airline_summary_df, weather_df):
    """生成 route_summary.csv"""
    print("生成 route_summary.csv...")
    
    route_list = []
    
    # 按航司和目的地分组
    if len(flights_df) == 0:
        return pd.DataFrame()
    
    grouped = flights_df.groupby(['airline_code', 'destination_code'])
    
    for (airline_code, destination_code), group in grouped:
        route = {
            'airline_code': airline_code,
            'destination_code': destination_code
        }
        
        # 从配置获取航司和目的地信息
        if airline_code in TARGET_AIRLINES:
            route['airline_name_zh'] = TARGET_AIRLINES[airline_code]['zh']
            route['airline_type'] = TARGET_AIRLINES[airline_code]['type']
        
        if destination_code in TARGET_AIRPORTS:
            route['destination_name'] = TARGET_AIRPORTS[destination_code]['zh']
            route['city_zh'] = TARGET_AIRPORTS[destination_code]['city']
        
        # 航班统计
        route['flight_count'] = len(group)
        
        # 计算日均航班数
        date_range = (group['flight_date'].max() - group['flight_date'].min()).days + 1
        route['daily_avg_flights'] = round(route['flight_count'] / date_range, 1) if date_range > 0 else 0
        
        # 最早和最晚起飞时间
        valid_times = group['scheduled_time'].dropna()
        if len(valid_times) > 0:
            def time_to_minutes(time_str):
                if pd.isna(time_str):
                    return None
                try:
                    parts = str(time_str).split(':')
                    return int(parts[0]) * 60 + int(parts[1])
                except:
                    return None
            
            time_minutes = valid_times.apply(time_to_minutes).dropna()
            if len(time_minutes) > 0:
                earliest_minutes = time_minutes.min()
                latest_minutes = time_minutes.max()
                route['earliest_departure'] = f"{earliest_minutes // 60:02d}:{earliest_minutes % 60:02d}:00"
                route['latest_departure'] = f"{latest_minutes // 60:02d}:{latest_minutes % 60:02d}:00"
            else:
                route['earliest_departure'] = None
                route['latest_departure'] = None
        else:
            route['earliest_departure'] = None
            route['latest_departure'] = None
        
        # 从 airline_summary 继承安全分和舒适分
        airline_row = airline_summary_df[airline_summary_df['airline_code'] == airline_code]
        if len(airline_row) > 0:
            route['safety_score'] = airline_row.iloc[0].get('safety_score')
            route['comfort_score'] = airline_row.iloc[0].get('comfort_score')
        else:
            route['safety_score'] = None
            route['comfort_score'] = None
        
        # 从 weather 计算天气评分
        weather_rows = weather_df[weather_df['airport_code'] == destination_code]
        if len(weather_rows) > 0:
            avg_safety_risk = weather_rows['safety_risk'].mean()
            avg_comfort_risk = weather_rows['comfort_risk'].mean()
            route['weather_safety_score'] = round((6 - avg_safety_risk) * 20, 1) if pd.notna(avg_safety_risk) else None
            route['weather_comfort_score'] = round((6 - avg_comfort_risk) * 20, 1) if pd.notna(avg_comfort_risk) else None
        else:
            route['weather_safety_score'] = None
            route['weather_comfort_score'] = None
        
        # 计算 composite_score
        safety_score = route.get('safety_score') or 0
        weather_safety_score = route.get('weather_safety_score') or 0
        comfort_score = route.get('comfort_score') or 0
        weather_comfort_score = route.get('weather_comfort_score') or 0
        
        # frequency_score
        frequency_score = min(route['daily_avg_flights'] / 3 * 100, 100)
        
        composite_score = (
            safety_score * 0.25 +
            weather_safety_score * 0.15 +
            comfort_score * 0.30 +
            weather_comfort_score * 0.10 +
            frequency_score * 0.20
        )
        route['composite_score'] = round(composite_score, 1)
        
        route_list.append(route)
    
    df_result = pd.DataFrame(route_list)
    print(f"  生成完成: {len(df_result)} 条记录")
    return df_result

def aggregate_route_monthly_summary(flights_df, airline_summary_df, weather_df):
    """生成 route_monthly_summary.csv - 按月统计航线数据"""
    print("生成 route_monthly_summary.csv...")
    
    route_list = []
    
    # 按航司、目的地和月份分组
    if len(flights_df) == 0:
        return pd.DataFrame()
    
    # 添加月份字段
    flights_with_month = flights_df.copy()
    flights_with_month['month'] = flights_with_month['flight_date'].apply(
        lambda x: x.month if pd.notna(x) else None
    )
    
    # 只处理9月、10月、11月的数据
    flights_with_month = flights_with_month[flights_with_month['month'].isin([9, 10, 11])]
    
    grouped = flights_with_month.groupby(['airline_code', 'destination_code', 'month'])
    
    for (airline_code, destination_code, month), group in grouped:
        route = {
            'airline_code': airline_code,
            'destination_code': destination_code,
            'month': month
        }
        
        # 从配置获取航司和目的地信息
        if airline_code in TARGET_AIRLINES:
            route['airline_name_zh'] = TARGET_AIRLINES[airline_code]['zh']
            route['airline_type'] = TARGET_AIRLINES[airline_code]['type']
        
        if destination_code in TARGET_AIRPORTS:
            route['destination_name'] = TARGET_AIRPORTS[destination_code]['zh']
            route['city_zh'] = TARGET_AIRPORTS[destination_code]['city']
        
        # 该月航班统计
        route['flight_count'] = len(group)
        
        # 计算该月日均航班数
        date_range = (group['flight_date'].max() - group['flight_date'].min()).days + 1
        route['daily_avg_flights'] = round(route['flight_count'] / date_range, 1) if date_range > 0 else 0
        
        # 最早和最晚起飞时间
        valid_times = group['scheduled_time'].dropna()
        if len(valid_times) > 0:
            def time_to_minutes(time_str):
                if pd.isna(time_str):
                    return None
                try:
                    parts = str(time_str).split(':')
                    return int(parts[0]) * 60 + int(parts[1])
                except:
                    return None
            
            time_minutes = valid_times.apply(time_to_minutes).dropna()
            if len(time_minutes) > 0:
                earliest_minutes = time_minutes.min()
                latest_minutes = time_minutes.max()
                route['earliest_departure'] = f"{earliest_minutes // 60:02d}:{earliest_minutes % 60:02d}:00"
                route['latest_departure'] = f"{latest_minutes // 60:02d}:{latest_minutes % 60:02d}:00"
            else:
                route['earliest_departure'] = None
                route['latest_departure'] = None
        else:
            route['earliest_departure'] = None
            route['latest_departure'] = None
        
        # 从 airline_summary 继承安全分和舒适分
        airline_row = airline_summary_df[airline_summary_df['airline_code'] == airline_code]
        if len(airline_row) > 0:
            route['safety_score'] = airline_row.iloc[0].get('safety_score')
            route['comfort_score'] = airline_row.iloc[0].get('comfort_score')
        else:
            route['safety_score'] = None
            route['comfort_score'] = None
        
        # 从 weather 计算该月的天气评分
        # 筛选该月的天气数据
        month_weather = weather_df[
            (weather_df['airport_code'] == destination_code) &
            (weather_df['weather_date'].apply(lambda x: x.month if pd.notna(x) else None) == month)
        ]
        
        if len(month_weather) > 0:
            avg_safety_risk = month_weather['safety_risk'].mean()
            avg_comfort_risk = month_weather['comfort_risk'].mean()
            route['weather_safety_score'] = round((6 - avg_safety_risk) * 20, 1) if pd.notna(avg_safety_risk) else None
            route['weather_comfort_score'] = round((6 - avg_comfort_risk) * 20, 1) if pd.notna(avg_comfort_risk) else None
        else:
            route['weather_safety_score'] = None
            route['weather_comfort_score'] = None
        
        # 计算该月的 composite_score
        safety_score = route.get('safety_score') or 0
        weather_safety_score = route.get('weather_safety_score') or 0
        comfort_score = route.get('comfort_score') or 0
        weather_comfort_score = route.get('weather_comfort_score') or 0
        
        # frequency_score
        frequency_score = min(route['daily_avg_flights'] / 3 * 100, 100)
        
        composite_score = (
            safety_score * 0.25 +
            weather_safety_score * 0.15 +
            comfort_score * 0.30 +
            weather_comfort_score * 0.10 +
            frequency_score * 0.20
        )
        route['composite_score'] = round(composite_score, 1)
        
        route_list.append(route)
    
    df_result = pd.DataFrame(route_list)
    print(f"  生成完成: {len(df_result)} 条记录")
    return df_result

# ==================== SQL Schema ====================

def generate_sql_schema():
    """生成MySQL建表脚本"""
    sql = """-- AirRoute Advisor 数据库建表脚本
-- 生成时间: {timestamp}

CREATE DATABASE IF NOT EXISTS airroute_advisor;
USE airroute_advisor;

CREATE TABLE airlines (
    airline_code VARCHAR(5) PRIMARY KEY,
    airline_name_en VARCHAR(50),
    airline_name_zh VARCHAR(50),
    airline_type ENUM('full_service', 'low_cost')
);

CREATE TABLE airports (
    airport_code CHAR(3) PRIMARY KEY,
    airport_name_en VARCHAR(100),
    airport_name_zh VARCHAR(50),
    city_zh VARCHAR(20)
);

CREATE TABLE flights (
    id INT AUTO_INCREMENT PRIMARY KEY,
    flight_date DATE NOT NULL,
    flight_number VARCHAR(10),
    airline_code VARCHAR(5),
    destination_code CHAR(3),
    destination_name VARCHAR(50),
    scheduled_time TIME,
    actual_time TIME,
    flight_status VARCHAR(20),
    departure_hour TINYINT,
    day_of_week TINYINT,
    is_weekend TINYINT,
    delay_minutes INT,
    terminal VARCHAR(10),
    gate VARCHAR(10),
    INDEX idx_date_dest (flight_date, destination_code),
    INDEX idx_airline (airline_code),
    FOREIGN KEY (airline_code) REFERENCES airlines(airline_code),
    FOREIGN KEY (destination_code) REFERENCES airports(airport_code)
);

CREATE TABLE safety_ratings (
    airline_code VARCHAR(5) PRIMARY KEY,
    safety_stars TINYINT,
    product_stars TINYINT,
    experience_rating DECIMAL(3,1),
    safety_score DECIMAL(5,1),
    product_score DECIMAL(5,1),
    FOREIGN KEY (airline_code) REFERENCES airlines(airline_code)
);

CREATE TABLE comfort_reviews (
    id INT AUTO_INCREMENT PRIMARY KEY,
    airline_code VARCHAR(5),
    overall_rating DECIMAL(3,1),
    seat_comfort DECIMAL(2,1),
    staff_service DECIMAL(2,1),
    food_rating DECIMAL(2,1),
    entertainment DECIMAL(2,1),
    ground_service DECIMAL(2,1),
    wifi_rating DECIMAL(2,1),
    value_rating DECIMAL(2,1),
    cabin_class ENUM('Economy','Premium Economy','Business','First','Unknown'),
    traveller_type VARCHAR(20),
    aircraft_type VARCHAR(20),
    route VARCHAR(100),
    review_date DATE,
    date_flown DATE,
    is_verified TINYINT,
    is_recommended TINYINT,
    review_title VARCHAR(100),
    review_text TEXT,
    INDEX idx_airline (airline_code),
    FOREIGN KEY (airline_code) REFERENCES airlines(airline_code)
);

CREATE TABLE weather (
    id INT AUTO_INCREMENT PRIMARY KEY,
    airport_code CHAR(3),
    weather_date DATE,
    avg_temp DECIMAL(4,1),
    max_temp DECIMAL(4,1),
    min_temp DECIMAL(4,1),
    precipitation DECIMAL(5,1),
    wind_speed INT,
    wind_gust INT,
    visibility INT,
    weather_code INT,
    weather_desc VARCHAR(20),
    risk_score_raw DECIMAL(3,2),
    safety_risk TINYINT,
    comfort_risk TINYINT,
    risk_level ENUM('Low','Medium','High'),
    UNIQUE KEY uk_airport_date (airport_code, weather_date),
    FOREIGN KEY (airport_code) REFERENCES airports(airport_code)
);

CREATE TABLE airline_summary (
    airline_code VARCHAR(5) PRIMARY KEY,
    airline_name_zh VARCHAR(50),
    airline_type ENUM('full_service', 'low_cost'),
    safety_stars TINYINT,
    safety_score DECIMAL(5,1),
    product_score DECIMAL(5,1),
    experience_rating DECIMAL(3,1),
    review_count INT,
    avg_overall DECIMAL(3,1),
    avg_seat DECIMAL(2,1),
    avg_staff DECIMAL(2,1),
    avg_food DECIMAL(2,1),
    avg_entertainment DECIMAL(2,1),
    avg_value DECIMAL(2,1),
    recommend_rate DECIMAL(5,1),
    comfort_score DECIMAL(5,1),
    flight_count INT,
    destinations VARCHAR(50),
    composite_score DECIMAL(5,1),
    INDEX idx_composite (composite_score DESC),
    INDEX idx_safety (safety_score DESC),
    INDEX idx_comfort (comfort_score DESC),
    FOREIGN KEY (airline_code) REFERENCES airlines(airline_code)
);

CREATE TABLE route_summary (
    id INT AUTO_INCREMENT PRIMARY KEY,
    airline_code VARCHAR(5),
    airline_name_zh VARCHAR(50),
    airline_type ENUM('full_service', 'low_cost'),
    destination_code CHAR(3),
    destination_name VARCHAR(50),
    city_zh VARCHAR(20),
    flight_count INT,
    daily_avg_flights DECIMAL(4,1),
    earliest_departure TIME,
    latest_departure TIME,
    safety_score DECIMAL(5,1),
    comfort_score DECIMAL(5,1),
    weather_safety_score DECIMAL(5,1),
    weather_comfort_score DECIMAL(5,1),
    composite_score DECIMAL(5,1),
    UNIQUE KEY uk_route (airline_code, destination_code),
    INDEX idx_dest_composite (destination_code, composite_score DESC),
    FOREIGN KEY (airline_code) REFERENCES airlines(airline_code),
    FOREIGN KEY (destination_code) REFERENCES airports(airport_code)
);

CREATE TABLE route_monthly_summary (
    id INT AUTO_INCREMENT PRIMARY KEY,
    airline_code VARCHAR(5),
    airline_name_zh VARCHAR(50),
    airline_type ENUM('full_service', 'low_cost'),
    destination_code CHAR(3),
    destination_name VARCHAR(50),
    city_zh VARCHAR(20),
    month TINYINT,
    flight_count INT,
    daily_avg_flights DECIMAL(4,1),
    earliest_departure TIME,
    latest_departure TIME,
    safety_score DECIMAL(5,1),
    comfort_score DECIMAL(5,1),
    weather_safety_score DECIMAL(5,1),
    weather_comfort_score DECIMAL(5,1),
    composite_score DECIMAL(5,1),
    UNIQUE KEY uk_route_month (airline_code, destination_code, month),
    INDEX idx_dest_month_composite (destination_code, month, composite_score DESC),
    INDEX idx_month (month),
    FOREIGN KEY (airline_code) REFERENCES airlines(airline_code),
    FOREIGN KEY (destination_code) REFERENCES airports(airport_code)
);
""".format(timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    
    return sql

# ==================== 主函数 ====================

def main():
    """主函数：执行数据清洗流程"""
    print("="*60)
    print("AirRoute Advisor - 数据清洗脚本")
    print("="*60)
    
    try:
        # 1. 生成基础配置表
        print("\n生成基础配置表...")
        airlines_df = generate_airlines_csv()
        airports_df = generate_airports_csv()
        
        # 2. 读取原始数据
        print("\n读取原始数据...")
        flights_raw = pd.read_csv(RAW_DATA_DIR / "flights_raw.csv")
        safety_raw = pd.read_csv(RAW_DATA_DIR / "safety_ratings_raw.csv")
        comfort_raw = pd.read_csv(RAW_DATA_DIR / "comfort_reviews_raw.csv")
        weather_raw = pd.read_csv(RAW_DATA_DIR / "weather_daily_raw.csv")
        
        print(f"  航班数据: {len(flights_raw)} 条")
        print(f"  安全评级数据: {len(safety_raw)} 条")
        print(f"  舒适度评价数据: {len(comfort_raw)} 条")
        print(f"  天气数据: {len(weather_raw)} 条")
        
        # 3. 清洗各表
        print("\n开始数据清洗...")
        flights_cleaned = clean_flights(flights_raw)
        safety_cleaned = clean_safety(safety_raw)
        comfort_cleaned = clean_comfort(comfort_raw)
        weather_cleaned = clean_weather(weather_raw)
        
        # 4. 生成聚合表
        print("\n生成聚合表...")
        airline_summary = aggregate_airline_summary(flights_cleaned, safety_cleaned, comfort_cleaned)
        route_summary = aggregate_route_summary(flights_cleaned, airline_summary, weather_cleaned)
        route_monthly_summary = aggregate_route_monthly_summary(flights_cleaned, airline_summary, weather_cleaned)
        
        # 5. 导出CSV文件
        print("\n导出清洗后的CSV文件...")
        airlines_df.to_csv(CLEANED_DATA_DIR / "airlines.csv", index=False, encoding='utf-8-sig')
        airports_df.to_csv(CLEANED_DATA_DIR / "airports.csv", index=False, encoding='utf-8-sig')
        flights_cleaned.to_csv(CLEANED_DATA_DIR / "flights.csv", index=False, encoding='utf-8-sig')
        safety_cleaned.to_csv(CLEANED_DATA_DIR / "safety_ratings.csv", index=False, encoding='utf-8-sig')
        comfort_cleaned.to_csv(CLEANED_DATA_DIR / "comfort_reviews.csv", index=False, encoding='utf-8-sig')
        weather_cleaned.to_csv(CLEANED_DATA_DIR / "weather.csv", index=False, encoding='utf-8-sig')
        airline_summary.to_csv(CLEANED_DATA_DIR / "airline_summary.csv", index=False, encoding='utf-8-sig')
        route_summary.to_csv(CLEANED_DATA_DIR / "route_summary.csv", index=False, encoding='utf-8-sig')
        route_monthly_summary.to_csv(CLEANED_DATA_DIR / "route_monthly_summary.csv", index=False, encoding='utf-8-sig')
        
        print("  [OK] airlines.csv")
        print("  [OK] airports.csv")
        print("  [OK] flights.csv")
        print("  [OK] safety_ratings.csv")
        print("  [OK] comfort_reviews.csv")
        print("  [OK] weather.csv")
        print("  [OK] airline_summary.csv")
        print("  [OK] route_summary.csv")
        print("  [OK] route_monthly_summary.csv")
        
        # 6. 生成SQL建表脚本
        print("\n生成SQL建表脚本...")
        sql_schema = generate_sql_schema()
        sql_file = SQL_DIR / "schema.sql"
        with open(sql_file, 'w', encoding='utf-8') as f:
            f.write(sql_schema)
        print(f"  [OK] schema.sql")
        
        # 7. 打印数据质量报告
        print("\n" + "="*60)
        print("数据质量报告")
        print("="*60)
        print(f"\n1. 航空公司表: {len(airlines_df)} 条")
        print(f"2. 机场表: {len(airports_df)} 条")
        print(f"3. 航班数据: {len(flights_cleaned)} 条")
        print(f"4. 安全评级数据: {len(safety_cleaned)} 条")
        print(f"5. 舒适度评价数据: {len(comfort_cleaned)} 条")
        print(f"6. 天气数据: {len(weather_cleaned)} 条")
        print(f"7. 航司汇总表: {len(airline_summary)} 条")
        print(f"8. 航线汇总表: {len(route_summary)} 条")
        print(f"9. 月度航线汇总表: {len(route_monthly_summary)} 条")
        
        print("\n" + "="*60)
        print("数据清洗完成！")
        print("="*60)
        
    except FileNotFoundError as e:
        print(f"\n错误: 找不到文件 - {e}")
        print("请确保 data/raw/ 目录下存在所有必需的CSV文件")
    except Exception as e:
        print(f"\n错误: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    main()
