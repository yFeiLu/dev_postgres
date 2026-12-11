# NMOP 多组学分析平台

## 总体目标

开发一个多组学分析平台, 供内网用户实现自助组学分析

## 总体设计
1. 前端使用 HTML 提供用户交互
2. postgres 作为中间层, 所有交互信息记录到数据库
3. fastapi 提供所有调度接口
4. snakemake 负责后台执行分析

## 现有数据库说明:
postgres 数据库在本机由 docker 部署, 端口: 5432

## 现阶段任务
1. 设计测试用的前端 HTML 页面

### 任务一: 设计前端 HTML 页面
1. 创建配置文件, 记录所有需要用到的路由, 在 thml 中, 所有的接口路径从该配置文件中读取
2. 当前需要设计一个登录页面:
    - 包含两个输入框: "邮箱", "密码". 两个功能按钮 "登录", "注册".
    - 整体色调是接近 "#ff6e1f" 的橙色, 可稍微降低透明度
    - 如果用户点击注册按钮, 替换主体输入框为三个: "用户名","邮箱","密码", 替换按钮为"注册并登录"
    - "登录" 按钮绑定到 FastAPI 接口: "test_api:20088/signin"
    - "注册并登录" 按钮绑定到 FastAPI 接口"test_api:20088/signup"
3. 设计登录后的主体页面:
    - 用户点击"登录"按钮或"注册并登录" 按钮后(登录按钮向 FastAPI 发送 post 请用, 该请求返回用户名), 自动跳转到当前主体页面
    - 右上角显示用户名, 信息由"登录"按钮或"注册并登录"按钮绑定的接口返回
    - 主体页面包含两大模块: "数据下载","数据分析"
    - 暂不实现详细功能
    - 色调与其他页面保持一致
4. 数据下载模块页面:
    - 用户点击主体页面中数据下载部分的"进入模块"按钮时, 进入数据下载页面
    - 页面顶部的用户信息等保持不变, 中间是功能区, 提供一些功能按钮, 具体有哪些待定, 下方数据展示区展示当前用户的所有下载任务
    - 功能按钮部分提供一个"提交下载任务"按钮, 点击该按钮后, 弹出一个参数输入框, 其中包含:
        - 1. 数据集编号: 要求用户输入数据集编号, 
        - 2. 下载链接文件: 要求用户上传一个下载链接文件,
        - 3. 格式类型: 要求数据在 'tar' 和 'directory' 选项中二选一, 默认选 'tar' 选项
    - 数据展示区展示一张表格, 顶部提供一个刷新和搜索按钮, 包含以下几列:
        - 1. 数据集: 对应 datasets 表的 dataset_name 字段
        - 2. 提交时间: 对应 datasets 表的 submit_at 字段
        - 3. 完成时间: 对应 datasets 表的 succeed_at 字段
        - 4. 任务状态: 对应 datasets 表的 status 字段, 如果值是'succeed', 用绿色突出, 如果是'error'用红色突出, 其他值用黄色突出

        - 点击"刷新"按钮时, 向数据集相关路由中的用户查询接口发送请求, 更新表格信息
        - 点击"搜索"按钮时, 弹出一个搜索功能区, 但不遮盖已展示的数据, 提供一个"查询"按钮, 该按钮向数据集相关路由的精确查询接口发送请求:
            - 对于数据集列, 支持按字符串模糊检索
            - 对于提交时间和完成时间列, 支持划定一个时间范围, 由用户选择起点和终点时间
            - 对于任务状态列, 列出可选状态, 支持用户多选
            - 以上各列的查询内容相互独立, 即用户可以只按一列查询, 也可以多列查询(此时结果取交集)
    - 每次进入该页面时, 自动向数据集相关路由中的用户查询接口发送请求, 查询当前用户提交的所有数据集(数据集相关路由的用户查询接口), 查询的结果展示在数据展示区的表格中, 接口返回的结果已经按照新提交在前的排序, 每页显示10条记录
5. 样本管理子模块:
    1. 将"数据下载"模块改为"数据管理模块"
    2. 在该模块下, 新增一个 "样本管理" 功能区, 提供一个 "样本管理"按钮, 点击该按钮后, 弹出所有属于该用户的数据集的所有样本
    3. 在数据下载页面的数据展示区, 这里列出了所有属于该用户的数据集, 点击某个数据集的名称时, 弹出属于该数据集的所有样本
    4. 弹出的样本信息包含: 样本名称, 数据集编号

### 任务二: 创建数据库配置文件
在后续的接口开发中, 不在接口脚本中写死数据库相关参数, 全部由数据库配置文件读取, 在接口脚本中, 通过 psycopg2 链接数据库
1. 在 apis 目录下有一个 config.postgres.yaml 空文件, 编辑该文件, 信息如下:
    - IP: 127.0.0.1
    - port: 5432
    - database: trypost
    - 可用表: users, datasets, analyses,

2. users 字段信息:
    - id: INTEGER, 自生成, 自增,
    - username: VARCHAR(50), 不可为空, 允许重复
    - email: VARCHAR(255), 不可为空, 不可重复
    - password_hash: TEXT, 在接口中由 argon2 PasswordHasher 转换而来
    - created_at: TIMESTAMPTZ, 默认当前时间戳
    - updated_at: TIMESTAMPTZ, 默认当前时间戳

3. datasets 字段信息:
    - id: BIGINT, 自生成, 自增,
    - dataset_name: VARCHAR(255), 不可为空, 不可重复
    - submitter_id: INTEGER, 外键, 关联到 users 表的 id 字段
    - succeed_at: TIMESTAMPTZ, 无默认值
    - status: TEXT, 默认为 'queued', 其他可选值包含 'downloading','succeed','error'

4. samples 字段信息:
    - id: BIGINT, 自生成, 自增
    - sample_name: VARCHAR(255), 允许重复, 不可为空
    - dataset_id: BIGINT, 外键, 关联到 datasets 表的 id 字段
    - created_at: TIMESTAMPTZ, 默认当前时间戳
    - 约束 dataset_sample_unique: UNIQUE (dataset_id, sample_name), 即统一数据集中样本名不能重复

### 任务三: 开发对应接口
1. 聚合 app 服务脚本:
    在 apis 目录下写一个 app.py 脚本, 聚合所有router, 提供正式 api 接口
2. 在 apis 目录下写一个 api-helper.md 说明文档, 
    - 声明 app 服务框架结构, 
    - 声明每个路由下每个接口的输入输出规范, 并给出一个示例
3. 登录相关路由, 包含两个接口, 在 apis 目录下有一个 router-login.py 空脚本, 修改该脚本实现下面接口 endpoint:
    - 注册接口: 检查用户输入的用户名, 邮箱是否合法, 包含格式规范和是否已在数据库中存在. 链接到数据库的 users 表, 插入用户, 
        - 如果成功插入, 返回值: {code: 200, data: {username:username, email: email}, message: 注册成功的提示语句}
        - 否则, 返回值: {code: 400, data:空字典, message: 注册失败的提示语句和原因}
    - 登录接口: 链接到数据库的 users 表 检查用户输入的邮箱是否存在, 密码是否正确.
        - 正确: 返回值: {code: 200, data: {username:username, email: email}, message: 登录成功的提示语句}
        - 否则, 返回值: {code: 400, data:空字典, message: 登录失败的提示语句和原因}
4. 数据集相关路由, 在 apis 目录下写一个 router-datasets.py 脚本, 实现下面接口:
    - 用户查询接口: 接收用户名参数, 从数据库的 datasets 表中查询 submitter_id 字段 == 当前用户 id (datasets.submitter_id 是 users.id 的关联外键)的所有条目, 返回这些条目的 dataset_name, submit_at, succeed_at 和 status 字段, 结果按 submit_at 从新到旧排序
    - 精确查询接口: 接收"查询"按钮发送的请求, 返回满足这些条件的条目, 返回方式与"用户查询接口"相同

### 任务四: 功能完善
1. 提供真实数据下载能力:在 apis 目录下, 我新增了 router-download.py 和 config.router.download.yaml 两个文件, 这两个文件提供了真实的下载能力, 你需要:
    - 修改 router-download.py 代码, 使其融入当前的系统
    - 在 router-download.py 代码中补充: MD5 校验完成后, 检索其目录下所有以 config.router.download.yaml 中定义的 fastq_suffix 结尾的文件, 取其 suffix 前的部分作为样本名, 将样本加入数据库的 samples 表
    - 在 html/downloads.html 模块中, 提交下载任务实现真正的: 向数据库 datasets 表中添加条目, 向 router-download 发送真实下载请求, 这可能对应 router-datasets 的修改