from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from .config import settings
from .models import Base


engine:AsyncEngine = create_async_engine(
    settings.DATABASE_URL,
    echo=False,          # 是否打印执行的 SQL（调试时设 True）
    pool_pre_ping=True,  # 取连接前先 ping，防拿到失效连接
)

if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
            
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # commit 后不把对象属性过期（省一次查询）
    autoflush=False,         # 不自动 flush，让你自己能控制提交时机
)

# FastAPI 依赖注入：接口里 db: AsyncSession = Depends(get_db) 时调用
async def get_db():
    """FastAPI 依赖注入：获取数据库会话"""
    async with AsyncSessionLocal() as session:
        try:
            yield session   # 把 session 交给接口使用
        finally:
            await session.close()  # 接口用完【一定】关闭，避免连接泄漏
            
            
async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)