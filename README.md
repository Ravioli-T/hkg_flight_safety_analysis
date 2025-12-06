# AirRoute Advisor 项目技术文档

## 项目概述

AirRoute Advisor 是一个航班安全和舒适度数据分析系统，采集并分析香港国际机场（HKG）飞往日本主要机场的航班数据。系统整合航班信息、安全评级、舒适度评价和天气数据，为前后端应用提供数据支持。

## 数据表结构

### 原始数据表 (data/raw)

#### 1. flights_raw.csv - 航班信息表
- **数据来源**: 香港国际机场开放数据API (`https://www.hongkongairport.com/flightinfo-rest/rest/flights/past`)
- **数据说明**: 存储从HKG出发飞往日本机场的历史航班信息
- **主要字段**: 航班号、航空公司代码、目的地、计划/实际起飞时间、航班状态、航站楼、登机口等
- **时间范围**: 支持D-91到D+14（今天往前91天到往后14天）

#### 2. safety_ratings_raw.csv - 安全评级表
- **数据来源**: AirlineRatings.com (`https://www.airlineratings.com/`)
- **数据说明**: 存储目标航空公司的安全评级和产品评级信息
- **主要字段**: 航空公司代码、安全星级、产品星级、乘客体验评分等
- **采集方式**: 网页爬虫抓取

#### 3. comfort_reviews_raw.csv - 舒适度评价表
- **数据来源**: Skytrax (`https://www.airlinequality.com/`)
- **数据说明**: 存储乘客对航班的各项服务评分和文字评价
- **主要字段**: 航空公司代码、总体评分、座椅舒适度、客舱服务、餐饮、娱乐、WiFi、性价比、评价正文等
- **采集方式**: 网页爬虫抓取多页评论数据

#### 4. weather_daily_raw.csv - 每日天气汇总表
- **数据来源**: Open-Meteo Archive API (`https://archive-api.open-meteo.com/v1/archive`)
- **数据说明**: 存储各机场的每日天气汇总数据
- **主要字段**: 机场代码、日期、平均/最高/最低温度、降水量、风速、阵风、能见度、天气代码、风险评分等

#### 5. weather_hourly_raw.csv - 每小时天气明细表
- **数据来源**: Open-Meteo Archive API (`https://archive-api.open-meteo.com/v1/archive`)
- **数据说明**: 存储各机场的每小时详细天气数据
- **主要字段**: 机场代码、日期时间、温度、湿度、降水量、天气代码、风速、阵风、能见度、云量、风险评分等

### 清洗后数据表 (data/cleaned)

#### 1. airlines.csv - 航空公司基础表
- **说明**: 航空公司主数据表，包含代码、中英文名称、类型（全服务/廉价航空）
- **清洗步骤**: 从配置生成，无需清洗

#### 2. airports.csv - 机场基础表
- **说明**: 机场主数据表，包含代码、中英文名称、所属城市
- **清洗步骤**: 从配置生成，无需清洗

#### 3. flights.csv - 航班信息表
- **说明**: 清洗后的航班数据，用于分析航班准点率和运行情况
- **清洗步骤**:
  - 筛选目标航空公司和目的地机场
  - 解析航班状态字段（"Dep 01:05" → actual_time, flight_status）
  - 计算延误分钟数（考虑跨天情况）
  - 提取出发小时、星期几、是否周末等时间特征
  - 标准化航站楼和登机口格式
  - 去重（按航班日期+航班号）

#### 4. safety_ratings.csv - 安全评级表
- **说明**: 清洗后的安全评级数据
- **清洗步骤**:
  - 筛选目标航空公司
  - 星级评分标准化（1-7星）
  - 计算安全评分和产品评分（星级×10）
  - 缺失值使用备用数据填充

#### 5. comfort_reviews.csv - 舒适度评价表
- **说明**: 清洗后的乘客评价数据
- **清洗步骤**:
  - 筛选目标航空公司
  - 评分字段标准化（0-10分，保留1位小数）
  - 舱位等级标准化（Economy/Business/First等）
  - 布尔字段转换（verified → is_verified, recommended → is_recommended）
  - 文本字段截断（review_title≤100字符，review_text≤500字符）
  - 去除换行符和特殊字符

#### 6. weather.csv - 天气数据表
- **说明**: 清洗后的每日天气数据，包含风险评估
- **清洗步骤**:
  - 筛选目标机场
  - 温度、降水量等数值字段精度统一（保留1位小数）
  - 风速、能见度等字段转换为整数
  - 天气代码映射为中文描述
  - 计算安全风险等级（1-5级，基于天气代码、阵风、能见度）
  - 计算舒适度风险等级（1-5级，基于天气代码、阵风、降水量）
  - 综合风险等级（Low/Medium/High）

#### 7. airline_summary.csv - 航空公司汇总表
- **说明**: 按航空公司聚合的汇总数据，用于前端展示
- **生成步骤**:
  - 合并安全评级、舒适度评价、航班数据
  - 计算平均评分（总体、座椅、服务、餐饮、娱乐、性价比）
  - 计算推荐率（is_recommended=1的比例）
  - 计算舒适度得分（平均总体评分×10）
  - 计算综合得分（安全得分×0.3 + 舒适度得分×0.4 + 频次得分×0.3）

#### 8. route_summary.csv - 航线汇总表
- **说明**: 按航空公司+目的地聚合的航线数据，用于路线推荐
- **生成步骤**:
  - 按航空公司代码和目的地代码分组
  - 统计航班数量、日均航班数
  - 提取最早和最晚出发时间
  - 关联航空公司汇总数据（安全得分、舒适度得分）
  - 关联天气数据（计算天气安全得分和舒适度得分）
  - 计算航线综合得分

#### 9. route_monthly_summary.csv - 月度航线汇总表
- **说明**: 按航空公司+目的地+月份聚合的月度航线数据，支持前端按月份筛选出行建议
- **生成步骤**:
  - 按航空公司代码、目的地代码和月份（9、10、11月）分组
  - 统计该月航班数量、日均航班数
  - 提取该月最早和最晚出发时间
  - 关联航空公司汇总数据（安全得分、舒适度得分）
  - 关联该月天气数据（计算该月天气安全得分和舒适度得分）
  - 计算该月航线综合得分
- **用途**: 支持前端UI的"出行时间"筛选功能，用户可以按月份（9月、10月、11月）查看不同月份的出行建议

## 数据库结构 (schema.sql)

`schema.sql` 定义了MySQL数据库的完整表结构，包含：

### 基础表
- **airlines**: 航空公司主表（主键：airline_code）
- **airports**: 机场主表（主键：airport_code）

### 业务表
- **flights**: 航班信息表（外键关联airlines和airports）
- **safety_ratings**: 安全评级表（外键关联airlines）
- **comfort_reviews**: 舒适度评价表（外键关联airlines）
- **weather**: 天气数据表（外键关联airports，唯一键：airport_code+weather_date）

### 汇总表
- **airline_summary**: 航空公司汇总表（外键关联airlines，含复合得分索引）
- **route_summary**: 航线汇总表（外键关联airlines和airports，唯一键：airline_code+destination_code）
- **route_monthly_summary**: 月度航线汇总表（外键关联airlines和airports，唯一键：airline_code+destination_code+month，支持按月份查询）

### 关键设计
- 外键约束确保数据完整性
- 索引优化查询性能（日期、目的地、航空公司、综合得分等）
- ENUM类型规范枚举值（航空公司类型、舱位等级、风险等级等）
- 时间字段使用DATE/TIME类型，便于时间范围查询

## 数据关联关系

- **airline_code**: 关联 `flights`、`safety_ratings`、`comfort_reviews`、`airline_summary`、`route_summary`、`route_monthly_summary`
- **airport_code**: 关联 `flights`、`weather`、`route_summary`、`route_monthly_summary`
- **date**: 时间关联字段，用于航班与天气数据的关联分析
- **month**: 月份字段（9、10、11），用于 `route_monthly_summary` 表的月度筛选

## 使用说明

1. **数据采集**: 运行 `collectors/` 目录下的采集脚本获取原始数据
2. **数据清洗**: 运行 `data_cleaning.py` 生成清洗后的CSV文件（包括月度统计表）
3. **数据库导入**: 执行 `data/schema.sql` 创建表结构，然后导入 `data/cleaned/` 目录下的CSV文件

## 前端查询示例

### 航线汇总表查询
```sql
-- 综合最优航线（前3条）
SELECT * FROM route_summary 
WHERE destination_code = 'NRT' 
ORDER BY composite_score DESC 
LIMIT 3;

-- 安全评分最高航线
SELECT * FROM route_summary 
WHERE destination_code = 'KIX' 
ORDER BY safety_score DESC 
LIMIT 3;
```

### 月度航线汇总表查询（支持按月份筛选）
```sql
-- 查询9月某目的地的最优航线（前3条）
SELECT * FROM route_monthly_summary 
WHERE destination_code = 'NRT' AND month = 9 
ORDER BY composite_score DESC 
LIMIT 3;

-- 查询10月某目的地的安全评分最高航线
SELECT * FROM route_monthly_summary 
WHERE destination_code = 'KIX' AND month = 10 
ORDER BY safety_score DESC 
LIMIT 3;

-- 查询11月某目的地的舒适度最佳航线
SELECT * FROM route_monthly_summary 
WHERE destination_code = 'HND' AND month = 11 
ORDER BY comfort_score DESC 
LIMIT 3;

-- 筛选廉航
SELECT * FROM route_monthly_summary 
WHERE destination_code = 'OKA' AND month = 9 AND airline_type = 'low_cost' 
ORDER BY composite_score DESC;
```
