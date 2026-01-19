# Database abstraction layer - supports both SQLite (local dev) and MySQL (production)
import os
import sqlite3
from urllib.parse import urlparse

# Try to import pymysql, but don't fail if not installed (for local dev)
try:
    import pymysql
    import pymysql.cursors
    MYSQL_AVAILABLE = True
except ImportError:
    MYSQL_AVAILABLE = False

# Detect database type from environment
DATABASE_URL = os.environ.get('DATABASE_URL', '')
USE_MYSQL = MYSQL_AVAILABLE and DATABASE_URL.startswith('mysql')


def get_db_config():
    """Parse DATABASE_URL into connection parameters."""
    if not DATABASE_URL:
        return None
    parsed = urlparse(DATABASE_URL)
    return {
        'host': parsed.hostname or 'localhost',
        'port': parsed.port or 3306,
        'user': parsed.username,
        'password': parsed.password,
        'database': parsed.path.lstrip('/'),
        'charset': 'utf8mb4'
    }


class DictRowWrapper:
    """Wrapper to make MySQL DictCursor rows behave like sqlite3.Row."""
    def __init__(self, data):
        self._data = data if data else {}
    
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self._data.values())[key]
        return self._data.get(key)
    
    def get(self, key, default=None):
        return self._data.get(key, default)
    
    def keys(self):
        return self._data.keys()
    
    def values(self):
        return self._data.values()
    
    def items(self):
        return self._data.items()


class MySQLConnectionWrapper:
    """Wrapper to make MySQL connection behave like sqlite3 connection."""
    
    def __init__(self, connection):
        self._conn = connection
        self._cursor = None
    
    def cursor(self):
        self._cursor = self._conn.cursor(pymysql.cursors.DictCursor)
        return MySQLCursorWrapper(self._cursor)
    
    def execute(self, sql, params=None):
        """Execute SQL with auto-converting ? placeholders to %s."""
        cursor = self._conn.cursor(pymysql.cursors.DictCursor)
        # Convert ? to %s for MySQL
        sql_converted = sql.replace('?', '%s')
        cursor.execute(sql_converted, params or ())
        return MySQLCursorWrapper(cursor)
    
    def commit(self):
        self._conn.commit()
    
    def close(self):
        self._conn.close()
    
    def __enter__(self):
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()


class MySQLCursorWrapper:
    """Wrapper for MySQL cursor to return dict-like rows."""
    
    def __init__(self, cursor):
        self._cursor = cursor
    
    def execute(self, sql, params=None):
        sql_converted = sql.replace('?', '%s')
        self._cursor.execute(sql_converted, params or ())
        return self
    
    def fetchone(self):
        row = self._cursor.fetchone()
        return DictRowWrapper(row) if row else None
    
    def fetchall(self):
        rows = self._cursor.fetchall()
        return [DictRowWrapper(r) for r in rows] if rows else []
    
    def __iter__(self):
        return iter(self.fetchall())


def get_db():
    """
    Get database connection.
    Returns SQLite connection for local dev, MySQL for production.
    Both return dict-like row access.
    """
    if USE_MYSQL:
        config = get_db_config()
        conn = pymysql.connect(
            host=config['host'],
            port=config['port'],
            user=config['user'],
            password=config['password'],
            database=config['database'],
            charset=config['charset'],
            cursorclass=pymysql.cursors.DictCursor
        )
        return MySQLConnectionWrapper(conn)
    else:
        # SQLite for local development
        conn = sqlite3.connect('attainment.db')
        conn.row_factory = sqlite3.Row
        return conn


def init_db():
    """
    Initialize database tables.
    Uses appropriate SQL syntax for SQLite or MySQL.
    """
    conn = get_db()
    c = conn.cursor() if hasattr(conn, 'cursor') else conn
    
    if USE_MYSQL:
        # MySQL table definitions
        tables = [
            '''CREATE TABLE IF NOT EXISTS moderation (
                id INT AUTO_INCREMENT PRIMARY KEY,
                subject VARCHAR(255) NOT NULL, 
                class_name VARCHAR(255) NOT NULL,
                original_teacher VARCHAR(255) NOT NULL, 
                assigned_moderator VARCHAR(255), 
                code VARCHAR(50),
                status VARCHAR(50) DEFAULT 'draft', 
                submitted_at TEXT, 
                finalized_at TEXT, 
                finalized_by VARCHAR(255),
                is_confirmed TINYINT DEFAULT 0
            )''',
            '''CREATE TABLE IF NOT EXISTS marks (
                id INT AUTO_INCREMENT PRIMARY KEY,
                subject VARCHAR(255) NOT NULL, 
                class_name VARCHAR(255) NOT NULL,
                roll_no VARCHAR(50) NOT NULL, 
                student_name VARCHAR(255), 
                marks_data TEXT,
                is_final TINYINT DEFAULT 0, 
                updated_at TEXT,
                season VARCHAR(100),
                tab_type VARCHAR(100) DEFAULT 'marks'
            )''',
            '''CREATE TABLE IF NOT EXISTS verification (
                id INT AUTO_INCREMENT PRIMARY KEY,
                subject VARCHAR(255) NOT NULL, 
                class_name VARCHAR(255) NOT NULL,
                original_teacher VARCHAR(255) NOT NULL,
                verifier1 VARCHAR(255), 
                verifier2 VARCHAR(255), 
                verifier1_status VARCHAR(50) DEFAULT 'pending',
                verifier2_status VARCHAR(50) DEFAULT 'pending', 
                created_at TEXT, 
                completed_at TEXT
            )''',
            '''CREATE TABLE IF NOT EXISTS verification_logs (
                id INT AUTO_INCREMENT PRIMARY KEY,
                subject VARCHAR(255) NOT NULL, 
                class_name VARCHAR(255) NOT NULL,
                verifier VARCHAR(255) NOT NULL, 
                roll_no VARCHAR(50) NOT NULL,
                question_id VARCHAR(100), 
                issue_type VARCHAR(100), 
                description TEXT,
                created_at TEXT
            )''',
            '''CREATE TABLE IF NOT EXISTS verifier_workload (
                faculty VARCHAR(255) PRIMARY KEY, 
                task_count INT DEFAULT 0
            )''',
            '''CREATE TABLE IF NOT EXISTS column_config (
                id INT AUTO_INCREMENT PRIMARY KEY,
                subject VARCHAR(255) NOT NULL, 
                class_name VARCHAR(255) NOT NULL,
                tab_type VARCHAR(100) NOT NULL,
                column_name VARCHAR(255) NOT NULL, 
                max_marks DECIMAL(10,2) DEFAULT 0,
                co_mapping VARCHAR(255),
                formula TEXT,
                created_at TEXT, 
                updated_at TEXT,
                UNIQUE KEY unique_col (subject, class_name, tab_type, column_name)
            )''',
            '''CREATE TABLE IF NOT EXISTS external_moderators (
                id INT AUTO_INCREMENT PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                designation VARCHAR(255),
                college VARCHAR(255),
                bank_name VARCHAR(255) NOT NULL,
                bank_account VARCHAR(100) NOT NULL,
                email VARCHAR(255) NOT NULL UNIQUE,
                added_by VARCHAR(255) NOT NULL,
                status VARCHAR(50) DEFAULT 'pending',
                approved_by VARCHAR(255),
                approved_at TEXT,
                created_at TEXT
            )''',
            '''CREATE TABLE IF NOT EXISTS moderation_assignments (
                id INT AUTO_INCREMENT PRIMARY KEY,
                subject VARCHAR(255) NOT NULL,
                class_name VARCHAR(255) NOT NULL,
                moderator_id INT,
                moderator_email VARCHAR(255) NOT NULL,
                access_code VARCHAR(50) NOT NULL,
                assigned_by VARCHAR(255) NOT NULL,
                status VARCHAR(50) DEFAULT 'pending',
                assigned_at TEXT,
                completed_at TEXT,
                season VARCHAR(100)
            )''',
            '''CREATE TABLE IF NOT EXISTS student_marks_history (
                id INT AUTO_INCREMENT PRIMARY KEY,
                roll_no VARCHAR(50) NOT NULL,
                student_name VARCHAR(255),
                subject VARCHAR(255) NOT NULL,
                class_name VARCHAR(255) NOT NULL,
                semester INT,
                season VARCHAR(100) NOT NULL,
                exam_type VARCHAR(100) NOT NULL,
                marks_data TEXT,
                total_marks DECIMAL(10,2),
                max_marks DECIMAL(10,2),
                entered_by VARCHAR(255),
                finalized_at TEXT,
                UNIQUE KEY unique_history (roll_no, subject, class_name, season, exam_type)
            )''',
            '''CREATE TABLE IF NOT EXISTS original_marks (
                id INT AUTO_INCREMENT PRIMARY KEY,
                subject VARCHAR(255) NOT NULL,
                class_name VARCHAR(255) NOT NULL,
                season VARCHAR(100),
                roll_no VARCHAR(50) NOT NULL,
                student_name VARCHAR(255),
                marks_data TEXT,
                saved_at TEXT,
                UNIQUE KEY unique_orig (subject, class_name, season, roll_no)
            )''',
            '''CREATE TABLE IF NOT EXISTS teacher_notifications (
                id INT AUTO_INCREMENT PRIMARY KEY,
                teacher VARCHAR(255) NOT NULL,
                subject VARCHAR(255) NOT NULL,
                class_name VARCHAR(255) NOT NULL,
                message TEXT NOT NULL,
                notification_type VARCHAR(50) DEFAULT 'info',
                is_read TINYINT DEFAULT 0,
                created_at TEXT
            )''',
            '''CREATE TABLE IF NOT EXISTS grace_marks_log (
                id INT AUTO_INCREMENT PRIMARY KEY,
                roll_no VARCHAR(50) NOT NULL,
                student_name VARCHAR(255),
                subject VARCHAR(255) NOT NULL,
                class_name VARCHAR(255) NOT NULL,
                original_marks DECIMAL(10,2),
                grace_marks DECIMAL(10,2),
                new_marks DECIMAL(10,2),
                applied_by VARCHAR(255) NOT NULL,
                reason TEXT,
                applied_at TEXT
            )'''
        ]
        
        for table_sql in tables:
            try:
                conn.execute(table_sql)
            except Exception as e:
                print(f"Table creation warning: {e}")
    else:
        # SQLite table definitions (original)
        c.execute('''CREATE TABLE IF NOT EXISTS moderation (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL, class_name TEXT NOT NULL,
            original_teacher TEXT NOT NULL, assigned_moderator TEXT, code TEXT,
            status TEXT DEFAULT 'draft', submitted_at TEXT, finalized_at TEXT, finalized_by TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS marks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL, class_name TEXT NOT NULL,
            roll_no TEXT NOT NULL, student_name TEXT, marks_data TEXT,
            is_final INTEGER DEFAULT 0, updated_at TEXT,
            tab_type TEXT DEFAULT 'marks'
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS verification (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL, class_name TEXT NOT NULL,
            original_teacher TEXT NOT NULL,
            verifier1 TEXT, verifier2 TEXT, verifier1_status TEXT DEFAULT 'pending',
            verifier2_status TEXT DEFAULT 'pending', created_at TEXT, completed_at TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS verification_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL, class_name TEXT NOT NULL,
            verifier TEXT NOT NULL, roll_no TEXT NOT NULL,
            question_id TEXT, issue_type TEXT, description TEXT,
            created_at TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS verifier_workload (
            faculty TEXT PRIMARY KEY, task_count INTEGER DEFAULT 0
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS column_config (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL, class_name TEXT NOT NULL,
            tab_type TEXT NOT NULL,
            column_name TEXT NOT NULL, max_marks REAL DEFAULT 0,
            co_mapping TEXT,
            formula TEXT,
            created_at TEXT, updated_at TEXT,
            UNIQUE(subject, class_name, tab_type, column_name)
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS external_moderators (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            designation TEXT,
            college TEXT,
            bank_name TEXT NOT NULL,
            bank_account TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            added_by TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            approved_by TEXT,
            approved_at TEXT,
            created_at TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS moderation_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL,
            class_name TEXT NOT NULL,
            moderator_id INTEGER,
            moderator_email TEXT NOT NULL,
            access_code TEXT NOT NULL,
            assigned_by TEXT NOT NULL,
            status TEXT DEFAULT 'pending',
            assigned_at TEXT,
            completed_at TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS student_marks_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            roll_no TEXT NOT NULL,
            student_name TEXT,
            subject TEXT NOT NULL,
            class_name TEXT NOT NULL,
            semester INTEGER,
            season TEXT NOT NULL,
            exam_type TEXT NOT NULL,
            marks_data TEXT,
            total_marks REAL,
            max_marks REAL,
            entered_by TEXT,
            finalized_at TEXT,
            UNIQUE(roll_no, subject, class_name, season, exam_type)
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS original_marks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL,
            class_name TEXT NOT NULL,
            season TEXT,
            roll_no TEXT NOT NULL,
            student_name TEXT,
            marks_data TEXT,
            saved_at TEXT,
            UNIQUE(subject, class_name, season, roll_no)
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS teacher_notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher TEXT NOT NULL,
            subject TEXT NOT NULL,
            class_name TEXT NOT NULL,
            message TEXT NOT NULL,
            notification_type TEXT DEFAULT 'info',
            is_read INTEGER DEFAULT 0,
            created_at TEXT
        )''')
        c.execute('''CREATE TABLE IF NOT EXISTS grace_marks_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            roll_no TEXT NOT NULL,
            student_name TEXT,
            subject TEXT NOT NULL,
            class_name TEXT NOT NULL,
            original_marks REAL,
            grace_marks REAL,
            new_marks REAL,
            applied_by TEXT NOT NULL,
            reason TEXT,
            applied_at TEXT
        )''')
        
        # SQLite migrations
        try:
            c.execute("ALTER TABLE column_config ADD COLUMN formula TEXT")
        except:
            pass
        try:
            c.execute("ALTER TABLE marks ADD COLUMN season TEXT")
        except:
            pass
        try:
            c.execute("ALTER TABLE moderation_assignments ADD COLUMN season TEXT")
        except:
            pass
        try:
            c.execute("ALTER TABLE moderation ADD COLUMN is_confirmed INTEGER DEFAULT 0")
        except:
            pass
        # Migration: Add tab_type column to marks table
        try:
            c.execute("ALTER TABLE marks ADD COLUMN tab_type TEXT DEFAULT 'marks'")
        except:
            pass
    
    conn.commit()
    conn.close()


def convert_upsert_sql(sql):
    """
    Convert SQLite INSERT OR REPLACE / INSERT OR IGNORE to MySQL syntax.
    This is a simple string replacement - works for basic cases.
    """
    if USE_MYSQL:
        if 'INSERT OR REPLACE INTO' in sql.upper():
            # For MySQL, use REPLACE INTO
            sql = sql.replace('INSERT OR REPLACE INTO', 'REPLACE INTO')
            sql = sql.replace('insert or replace into', 'REPLACE INTO')
        elif 'INSERT OR IGNORE INTO' in sql.upper():
            # For MySQL, use INSERT IGNORE INTO
            sql = sql.replace('INSERT OR IGNORE INTO', 'INSERT IGNORE INTO')
            sql = sql.replace('insert or ignore into', 'INSERT IGNORE INTO')
    return sql
