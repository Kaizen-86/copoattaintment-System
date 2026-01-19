# Database configuration for MySQL/SQLite switching
import os
from urllib.parse import urlparse

def get_database_config():
    """
    Get database configuration from environment.
    Returns dict with connection parameters.
    Falls back to SQLite if DATABASE_URL not set.
    """
    database_url = os.environ.get('DATABASE_URL')
    
    if not database_url:
        # Local development - use SQLite
        return {
            'type': 'sqlite',
            'database': 'attainment.db'
        }
    
    # Parse MySQL URL: mysql://user:pass@host:port/dbname
    parsed = urlparse(database_url)
    
    return {
        'type': 'mysql',
        'host': parsed.hostname or 'localhost',
        'port': parsed.port or 3306,
        'user': parsed.username,
        'password': parsed.password,
        'database': parsed.path.lstrip('/'),
        'charset': 'utf8mb4'
    }
