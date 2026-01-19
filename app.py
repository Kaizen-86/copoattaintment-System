from flask import Flask, render_template, request, redirect, url_for, session, send_file, jsonify
import pandas as pd
import os, json, io, random, string
import smtplib
from db import get_db, init_db, convert_upsert_sql, USE_MYSQL
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime

app = Flask(__name__)
app.secret_key = 'session_key_dynamic_secure'
app.config['UPLOAD_FOLDER'] = 'uploads'

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
SECRETS_FILE = "user_secrets.json"
DB_FILE = "attainment.db"
ADMIN_CONFIG_FILE = "admin_config.json"

# --- ADMIN CONFIG ---
def get_admin_config():
    """Get admin configuration. Create default if not exists."""
    if not os.path.exists(ADMIN_CONFIG_FILE):
        default_config = {
            "username": "krishna",
            "password": "123",
            "email": "",
            "reset_code": None,
            "reset_code_expiry": None
        }
        with open(ADMIN_CONFIG_FILE, "w") as f:
            json.dump(default_config, f, indent=2)
        return default_config
    with open(ADMIN_CONFIG_FILE) as f:
        return json.load(f)

def save_admin_config(config):
    with open(ADMIN_CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)

def verify_admin(username, password):
    config = get_admin_config()
    return username == config['username'] and password == config['password']

def is_admin_session():
    return session.get('admin_logged_in', False)

def generate_reset_code():
    return ''.join(random.choices(string.digits, k=6))

# --- EMAIL CONFIG ---
EMAIL_CONFIG = {
    "smtp_server": "smtp.gmail.com",
    "smtp_port": 587,
    "sender_email": "tsdc27261@gmail.com",
    "sender_password": "gfao oxnj lfck ixlk",
    "enabled": True
}

def send_moderation_email(to_email, moderator_name, subject_name, access_code):
    """Send moderation access code to moderator."""
    if not EMAIL_CONFIG["enabled"]:
        # Email not configured - return code for display
        return {"success": True, "code": access_code, "message": "Email disabled - code shown"}
    
    try:
        msg = MIMEMultipart()
        msg["From"] = EMAIL_CONFIG["sender_email"]
        msg["To"] = to_email
        msg["Subject"] = f"Moderation Access Code for {subject_name}"
        
        body = f"""
Dear {moderator_name},

You have been assigned to moderate marks for: {subject_name}

Your Access Code: {access_code}

Please go to the Moderator Portal and enter:
- Email: {to_email}
- Access Code: {access_code}

This code is valid for one-time use.

Regards,
NBA Attainment System
"""
        msg.attach(MIMEText(body, "plain"))
        
        with smtplib.SMTP(EMAIL_CONFIG["smtp_server"], EMAIL_CONFIG["smtp_port"]) as server:
            server.starttls()
            server.login(EMAIL_CONFIG["sender_email"], EMAIL_CONFIG["sender_password"])
            server.send_message(msg)
        
        return {"success": True, "message": "Email sent successfully"}
    except Exception as e:
        return {"success": False, "error": str(e), "code": access_code}


# --- DATABASE SETUP ---
# Database functions imported from db.py module
# Initializing database tables
init_db()

# --- HELPER FUNCTIONS ---
# get_db() is imported from db.py

def get_secrets():
    if not os.path.exists(SECRETS_FILE): return {}
    with open(SECRETS_FILE) as f: return json.load(f)

def save_secret(u, p):
    s = get_secrets(); s[u] = p
    with open(SECRETS_FILE, "w") as f: json.dump(s, f)

def get_df(name):
    p = os.path.join(app.config['UPLOAD_FOLDER'], name)
    return pd.read_excel(p) if os.path.exists(p) else None

def is_system_ready():
    return all(os.path.exists(os.path.join(app.config['UPLOAD_FOLDER'], f)) 
               for f in ['student.xlsx', 'faculty.xlsx', 'pattern.xlsx'])

def normalize_columns(df):
    if df is None: return None
    df.columns = [str(c).strip() for c in df.columns]
    rename_map = {'Subject Name': 'Subject_Name', 'subject_name': 'Subject_Name',
                  'Faculty Name': 'Faculty_Name', 'faculty_name': 'Faculty_Name',
                  'Student Name': 'Student_Name', 'student_name': 'Student_Name',
                  'Roll No': 'Roll_No', 'Roll_no': 'Roll_No'}
    df.rename(columns=rename_map, inplace=True)
    return df

def generate_code():
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))

def is_admin(user):
    # Check if user is logged in as admin via separate admin login
    return is_admin_session()


def get_all_faculty():
    df = get_df('faculty.xlsx')
    if df is not None:
        df = normalize_columns(df)
        if 'Faculty_Name' in df.columns:
            return df['Faculty_Name'].unique().tolist()
    return []

def get_least_loaded_verifiers(exclude_teacher, count=2):
    """Get verifiers with least workload, excluding the original teacher."""
    all_faculty = get_all_faculty()
    eligible = [f for f in all_faculty if f != exclude_teacher]
    
    conn = get_db()
    # Initialize workload for all faculty
    for f in eligible:
        conn.execute("INSERT OR IGNORE INTO verifier_workload (faculty, task_count) VALUES (?, 0)", (f,))
    conn.commit()
    
    # Get by least workload
    rows = conn.execute("""SELECT faculty FROM verifier_workload 
                           WHERE faculty IN ({}) ORDER BY task_count ASC LIMIT ?"""
                        .format(','.join('?' * len(eligible))), 
                        eligible + [count]).fetchall()
    conn.close()
    
    return [r['faculty'] for r in rows] if rows else eligible[:count]

def increment_verifier_workload(verifiers):
    conn = get_db()
    for v in verifiers:
        conn.execute("UPDATE verifier_workload SET task_count = task_count + 1 WHERE faculty = ?", (v,))
    conn.commit()
    conn.close()

def save_marks_to_db(subject, class_name, marks_df, is_final=0, season=None, tab_type='marks'):
    """Save marks to database, isolated by tab_type (internal/external/practical/marks)."""
    conn = get_db()
    # Include season and tab_type in the delete to ensure data isolation
    if season:
        conn.execute("DELETE FROM marks WHERE subject=? AND class_name=? AND season=? AND tab_type=?", (subject, class_name, season, tab_type))
    else:
        conn.execute("DELETE FROM marks WHERE subject=? AND class_name=? AND tab_type=?", (subject, class_name, tab_type))
    for _, row in marks_df.iterrows():
        marks_data = json.dumps({k: v for k, v in row.items() if k not in ['Roll_No', 'Student_Name']})
        conn.execute("INSERT INTO marks (subject, class_name, roll_no, student_name, marks_data, is_final, updated_at, season, tab_type) VALUES (?,?,?,?,?,?,?,?,?)",
                     (subject, class_name, str(row['Roll_No']), row.get('Student_Name', ''), marks_data, is_final, datetime.now().isoformat(), season, tab_type))
    conn.commit()
    conn.close()

def load_marks_from_db(subject, class_name, season=None, tab_type=None):
    """Load marks from database, optionally filtered by tab_type."""
    conn = get_db()
    if season and tab_type:
        rows = conn.execute("SELECT * FROM marks WHERE subject=? AND class_name=? AND season=? AND tab_type=?", (subject, class_name, season, tab_type)).fetchall()
    elif season:
        rows = conn.execute("SELECT * FROM marks WHERE subject=? AND class_name=? AND season=?", (subject, class_name, season)).fetchall()
    elif tab_type:
        rows = conn.execute("SELECT * FROM marks WHERE subject=? AND class_name=? AND tab_type=?", (subject, class_name, tab_type)).fetchall()
    else:
        rows = conn.execute("SELECT * FROM marks WHERE subject=? AND class_name=?", (subject, class_name)).fetchall()
    conn.close()
    if not rows: return None
    data = []
    for row in rows:
        marks = json.loads(row['marks_data'])
        marks['Roll_No'] = row['roll_no']
        marks['Student_Name'] = row['student_name']
        data.append(marks)
    return pd.DataFrame(data)

def get_questions_from_pattern(exam_type=None):
    df_pat = pd.read_excel(os.path.join(app.config['UPLOAD_FOLDER'], 'pattern.xlsx'), header=None)
    idx = -1
    for i, r in df_pat.iterrows():
        row_str = str(r.values).upper()
        if exam_type and exam_type != 'default':
            if exam_type.upper() in row_str and "MAIN QUESTIONS" in row_str: idx = i; break
        else:
            if "MAIN QUESTIONS" in row_str: idx = i; break
    questions = []
    if idx != -1 and idx + 3 < len(df_pat):
        q_main = df_pat.iloc[idx].tolist()
        q_sub = df_pat.iloc[idx+2].tolist() if idx+2 < len(df_pat) else []
        q_max = df_pat.iloc[idx+3].tolist() if idx+3 < len(df_pat) else []
        for i in range(1, len(q_main)):
            if str(q_main[i]).lower() not in ['nan', 'total', '']:
                questions.append({'id': f"{q_main[i]}-{q_sub[i] if i < len(q_sub) else ''}", 
                                  'max': q_max[i] if i < len(q_max) and pd.notna(q_max[i]) else 0})
    return questions

def get_subject_semester(subject, class_name):
    """Get semester for a subject and class from roles.xlsx."""
    df = get_df('roles.xlsx')
    if df is not None:
        df = normalize_columns(df)
        if 'Semester' in df.columns:
            row = df[(df['Subject_Name'] == subject) & (df['Class'] == class_name)]
            if not row.empty:
                return str(row.iloc[0]['Semester'])
    return ''

def check_has_overall_role(subject_row):
    return 'overall' in str(subject_row.get('Exam_Role', '')).lower()

def get_column_config(subject, class_name, tab_type):
    """Get column configuration for a subject/class/tab."""
    conn = get_db()
    rows = conn.execute("""SELECT * FROM column_config 
                           WHERE subject=? AND class_name=? AND tab_type=?
                           ORDER BY id""", (subject, class_name, tab_type)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def save_column_config(subject, class_name, tab_type, column_name, max_marks, co_mapping, formula=None):
    """Save a column configuration."""
    conn = get_db()
    conn.execute("""INSERT OR REPLACE INTO column_config 
                    (subject, class_name, tab_type, column_name, max_marks, co_mapping, formula, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (subject, class_name, tab_type, column_name, max_marks, co_mapping, formula,
                  datetime.now().isoformat(), datetime.now().isoformat()))
    conn.commit()
    conn.close()

def delete_column_config(subject, class_name, tab_type, column_name):
    """Delete a column configuration."""
    conn = get_db()
    conn.execute("""DELETE FROM column_config 
                    WHERE subject=? AND class_name=? AND tab_type=? AND column_name=?""",
                 (subject, class_name, tab_type, column_name))
    conn.commit()
    conn.close()

def get_available_cos():
    """Get available COs from the copo.xlsx file."""
    try:
        df_copo = get_df('copo.xlsx')
        if df_copo is not None:
            # Try to get CO columns
            cos = [col for col in df_copo.columns if str(col).upper().startswith('CO')]
            if cos:
                return sorted(cos)
    except:
        pass
    return ['CO1', 'CO2', 'CO3', 'CO4', 'CO5', 'CO6']

def get_copo_subjects():
    """Get list of subjects from multi-subject copo.xlsx file."""
    try:
        df = pd.read_excel(os.path.join(app.config['UPLOAD_FOLDER'], 'copo.xlsx'), header=None)
        subjects = []
        for i, row in df.iterrows():
            cell = str(row[0]).strip() if pd.notna(row[0]) else ''
            # Subject headers are in column A, have PO columns next to them
            # Skip CO1, CO2, etc. and empty cells
            if cell and not cell.upper().startswith('CO') and cell.upper() not in ['X', 'NAN', '']:
                # Check if this looks like a subject header (has PO1 in same row)
                has_po = any('PO' in str(c).upper() for c in row[1:5] if pd.notna(c))
                if has_po:
                    subjects.append({'name': cell, 'row': i})
        return subjects
    except Exception as e:
        print(f"Error parsing copo subjects: {e}")
        return []

def get_copo_for_subject(subject_name):
    """Get CO-PO mapping DataFrame for a specific subject from multi-subject copo.xlsx."""
    try:
        df = pd.read_excel(os.path.join(app.config['UPLOAD_FOLDER'], 'copo.xlsx'), header=None)
        
        # Find the row where this subject starts
        subject_row = None
        for i, row in df.iterrows():
            cell = str(row[0]).strip() if pd.notna(row[0]) else ''
            if cell.upper() == subject_name.upper():
                subject_row = i
                break
        
        if subject_row is None:
            # Subject not found, try to use the default (first subject or whole file)
            return get_df('copo.xlsx')
        
        # Find where this subject's data ends (next subject, empty row, or end of file)
        end_row = len(df)
        for i in range(subject_row + 1, len(df)):
            cell = str(df.iloc[i, 0]).strip() if pd.notna(df.iloc[i, 0]) else ''
            
            # Stop at empty row
            if not cell or cell.upper() == 'NAN':
                end_row = i
                break
            
            # Stop at another subject header
            if not cell.upper().startswith('CO') and cell.upper() not in ['X', 'NAN', '']:
                # Check if this is another subject header (has PO in same row)
                has_po = any('PO' in str(c).upper() for c in df.iloc[i, 1:5] if pd.notna(c))
                if has_po:
                    end_row = i
                    break
        
        # Extract subject's CO-PO data
        # Header row is subject_row, data rows are subject_row+1 to end_row-1
        header_row = df.iloc[subject_row].tolist()
        data_rows = df.iloc[subject_row + 1:end_row]
        
        # Filter out any empty rows (where first column is NaN)
        data_rows = data_rows[data_rows.iloc[:, 0].notna()]
        data_rows = data_rows[data_rows.iloc[:, 0].astype(str).str.strip() != '']
        
        # Create new DataFrame with proper headers
        result_df = data_rows.copy()
        result_df.columns = header_row
        result_df = result_df.reset_index(drop=True)
        
        # Rename first column to 'CO' if it's the subject name
        if result_df.columns[0] == subject_name:
            result_df = result_df.rename(columns={subject_name: 'CO'})
        
        return result_df
    except Exception as e:
        print(f"Error getting copo for subject {subject_name}: {e}")
        return get_df('copo.xlsx')


def get_questions_for_tab(subject, class_name, tab_type):
    """Get questions/columns for a tab - either from config or pattern."""
    # First check if teacher has defined custom columns
    config = get_column_config(subject, class_name, tab_type)
    if config:
        return [{'id': c['column_name'], 'max': c['max_marks'], 'co': c['co_mapping'], 'formula': c.get('formula', '')} for c in config]
    # Fall back to pattern file
    return get_questions_from_pattern(tab_type)


def get_moderation_status(subject, class_name):
    conn = get_db()
    row = conn.execute("SELECT * FROM moderation WHERE subject=? AND class_name=?", (subject, class_name)).fetchone()
    conn.close()
    return dict(row) if row else None

def get_verification_status(subject, class_name):
    conn = get_db()
    row = conn.execute("SELECT * FROM verification WHERE subject=? AND class_name=?", (subject, class_name)).fetchone()
    conn.close()
    return dict(row) if row else None

def get_verification_logs(subject, class_name):
    conn = get_db()
    rows = conn.execute("SELECT * FROM verification_logs WHERE subject=? AND class_name=? ORDER BY created_at DESC", 
                        (subject, class_name)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

# --- ROUTES ---

@app.route('/', methods=['GET', 'POST'])
def index():
    if request.args.get('action') == 'reset':
        for f in os.listdir(app.config['UPLOAD_FOLDER']):
            try: os.remove(os.path.join(app.config['UPLOAD_FOLDER'], f))
            except: pass
        session.clear()
        if os.path.exists(DB_FILE): os.remove(DB_FILE)
        init_db()
        return redirect(url_for('index'))

    if request.args.get('action') == 'logout':
        session.clear()
        return redirect(url_for('index'))

    if 'user' in session and 'session_year' not in session:
        return render_template('index.html', view='session_setup')

    if 'user' in session:
        user = session['user']
        df_roles = get_df('roles.xlsx')
        if df_roles is None: return render_template('index.html', view='dashboard', user=user, subjects=[], error="Roles missing.")
        df_roles = normalize_columns(df_roles)
        if 'Subject_Name' not in df_roles.columns: return "Error: Subject_Name column missing"

        my_subjects = df_roles[df_roles['Faculty_Name'] == user].to_dict('records')
        if not my_subjects: return render_template('index.html', view='dashboard', user=user, subjects=[], error="No subjects.")

        sel_sub = request.args.get('subject', my_subjects[0]['Subject_Name'])
        subject_row = next((x for x in my_subjects if x['Subject_Name'] == sel_sub), my_subjects[0])
        sel_class = subject_row.get('Class', 'Unknown')
        has_overall = check_has_overall_role(subject_row)
        active_tab = request.args.get('tab', 'internal' if has_overall else 'marks')

        # Verification does NOT lock - teacher can edit after verification
        # Only pending_moderation and finalized lock marks
        mod_status = get_moderation_status(sel_sub, sel_class)
        ver_status = get_verification_status(sel_sub, sel_class)
        ver_logs = get_verification_logs(sel_sub, sel_class)
        is_locked = mod_status and mod_status['status'] in ['pending_moderation', 'finalized']

        if has_overall and active_tab in ['internal', 'external', 'practical']:
            questions = get_questions_for_tab(sel_sub, sel_class, active_tab)
            if not questions: questions = get_questions_from_pattern()
        else:
            questions = get_questions_from_pattern()
        
        # Get column config and available COs for the current tab
        column_config = get_column_config(sel_sub, sel_class, active_tab) if has_overall else []
        available_cos = get_available_cos()
        
        # Get teacher notifications
        conn = get_db()
        notifications = conn.execute("""SELECT * FROM teacher_notifications 
                                       WHERE teacher=? AND is_read=0 
                                       ORDER BY created_at DESC LIMIT 5""", (user,)).fetchall()
        notifications = [dict(n) for n in notifications]
        conn.close()

        df_stu = get_df('student.xlsx')
        if df_stu is not None: df_stu = normalize_columns(df_stu)
        all_students = df_stu[df_stu['Class'] == sel_class][['Roll_No', 'Student_Name']].to_dict('records')

        marks_cache = {}
        current_season = session.get('session_season')
        # Load marks filtered by tab_type (internal/external/practical/marks)
        saved_df = load_marks_from_db(sel_sub, sel_class, current_season, active_tab)
        if saved_df is not None:
            for _, row in saved_df.iterrows():
                r_no = str(row['Roll_No']).split('.')[0]
                for col in saved_df.columns:
                    if col not in ['Roll_No', 'Student_Name']:
                        marks_cache[f"m_{r_no}_{col}"] = row[col]

        msg = None
        if request.method == 'POST' and 'marks_upload' in request.files:
            f = request.files['marks_upload']
            if f.filename:
                try:
                    df_uploaded = pd.read_csv(f) if f.filename.endswith('.csv') else pd.read_excel(f)
                    df_uploaded = normalize_columns(df_uploaded)
                    for _, row in df_uploaded.iterrows():
                        r_no = str(row['Roll_No']).split('.')[0]
                        for col in df_uploaded.columns:
                            if col not in ['Roll_No', 'Student_Name', 'TOTAL']:
                                marks_cache[f"m_{r_no}_{col}"] = row[col]
                    msg = "✅ Marks restored!"
                except Exception as e: msg = f"Error: {e}"

        return render_template('index.html', view='dashboard', user=user, 
                               subjects=my_subjects, curr_sub=sel_sub, curr_class=sel_class,
                               questions=questions, students=all_students, marks_cache=marks_cache, msg=msg,
                               has_overall=has_overall, active_tab=active_tab, is_locked=is_locked, 
                               mod_status=mod_status, ver_status=ver_status, ver_logs=ver_logs,
                               all_faculty=get_all_faculty(), is_admin=is_admin(user),
                               session_year=session.get('session_year'), session_season=session.get('session_season'),
                               column_config=column_config, available_cos=available_cos, notifications=notifications)

    if request.method == 'POST' and 'student_file' in request.files:
        for field, filename in {'student_file': 'student.xlsx', 'faculty_file': 'faculty.xlsx', 
                                'mapping_file': 'mapping.xlsx', 'roles_file': 'roles.xlsx', 
                                'pattern_file': 'pattern.xlsx', 'copo_file': 'copo.xlsx'}.items():
            f = request.files.get(field)
            if f and f.filename: f.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        return redirect(url_for('index'))

    if not is_system_ready(): return render_template('index.html', view='upload')

    df_fac = get_df('faculty.xlsx')
    names = []
    if df_fac is not None:
        df_fac = normalize_columns(df_fac)
        names = df_fac['Faculty_Name'].unique().tolist() if 'Faculty_Name' in df_fac.columns else []

    if request.method == 'POST':
        u, p, act = request.form.get('username'), request.form.get('password'), request.form.get('action')
        secrets = get_secrets()
        if act == 'register': save_secret(u, p); session['user'] = u; return redirect(url_for('index'))
        elif act == 'login':
            if secrets.get(u) == p: session['user'] = u; return redirect(url_for('index'))
            else: return render_template('index.html', view='login', names=names, error="Wrong Password")
    return render_template('index.html', view='login', names=names)


@app.route('/set_session', methods=['POST'])
def set_session():
    season = request.form.get('season')  # e.g., "Winter2026"
    session['session_season'] = season
    # Extract year from season for backwards compatibility
    import re
    match = re.search(r'(\d{4})$', season)
    session['session_year'] = match.group(1) if match else str(datetime.now().year)
    return redirect(url_for('index'))


@app.route('/api/notification/dismiss', methods=['GET'])
def dismiss_notification():
    """Mark a notification as read."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    notif_id = request.args.get('id', type=int)
    if notif_id:
        conn = get_db()
        conn.execute("UPDATE teacher_notifications SET is_read=1 WHERE id=? AND teacher=?", 
                     (notif_id, session['user']))
        conn.commit()
        conn.close()
    return jsonify({'success': True})


@app.route('/api/columns/add', methods=['POST'])
def add_column():
    """Add a new column configuration."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    subject = request.form.get('subject')
    class_name = request.form.get('class_name')
    tab_type = request.form.get('tab_type')
    column_name = request.form.get('column_name', '').strip()
    max_marks = float(request.form.get('max_marks', 0) or 0)
    co_mapping = request.form.get('co_mapping', '')  # Comma-separated COs
    formula = request.form.get('formula', '')  # For calculated columns (e.g., AVG:Q1,Q2,Q3)
    
    if not column_name:
        return jsonify({'error': 'Column name is required'}), 400
    
    save_column_config(subject, class_name, tab_type, column_name, max_marks, co_mapping, formula if formula else None)
    return jsonify({'success': True, 'message': f'Column "{column_name}" added'})


@app.route('/api/columns/delete', methods=['POST'])
def delete_column():
    """Delete a column configuration."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    subject = request.form.get('subject')
    class_name = request.form.get('class_name')
    tab_type = request.form.get('tab_type')
    column_name = request.form.get('column_name')
    
    delete_column_config(subject, class_name, tab_type, column_name)
    return jsonify({'success': True, 'message': f'Column "{column_name}" deleted'})


@app.route('/api/columns/get')
def get_columns():
    """Get all columns for a subject/class/tab."""
    subject = request.args.get('subject')
    class_name = request.args.get('class_name')
    tab_type = request.args.get('tab_type')
    
    columns = get_column_config(subject, class_name, tab_type)
    available_cos = get_available_cos()
    return jsonify({'columns': columns, 'available_cos': available_cos})


# --- EXTERNAL MODERATOR ROUTES ---

@app.route('/api/moderator/register', methods=['POST'])
def register_moderator():
    """Register a new external moderator."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    name = request.form.get('name', '').strip()
    designation = request.form.get('designation', '').strip()
    college = request.form.get('college', '').strip()
    bank_name = request.form.get('bank_name', '').strip()
    bank_account = request.form.get('bank_account', '').strip()
    email = request.form.get('email', '').strip().lower()
    
    if not name or not email or not bank_name or not bank_account:
        return jsonify({'error': 'Name, Email, Bank Name and Account are required'}), 400
    
    conn = get_db()
    try:
        conn.execute("""INSERT INTO external_moderators 
                        (name, designation, college, bank_name, bank_account, email, added_by, status, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
                     (name, designation, college, bank_name, bank_account, email, session['user'], datetime.now().isoformat()))
        conn.commit()
        conn.close()
        return jsonify({'success': True, 'message': 'Moderator registered. Pending admin approval.'})
    except sqlite3.IntegrityError:
        conn.close()
        return jsonify({'error': 'Email already registered'}), 400


@app.route('/api/moderator/my-list')
def get_my_moderators():
    """Get moderators registered by current faculty."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    conn = get_db()
    rows = conn.execute("SELECT * FROM external_moderators WHERE added_by = ? ORDER BY created_at DESC",
                        (session['user'],)).fetchall()
    conn.close()
    return jsonify({'moderators': [dict(r) for r in rows]})


@app.route('/api/moderator/approved')
def get_approved_moderators():
    """Get all approved moderators."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    conn = get_db()
    rows = conn.execute("SELECT * FROM external_moderators WHERE status = 'approved' ORDER BY name").fetchall()
    conn.close()
    return jsonify({'moderators': [dict(r) for r in rows]})


@app.route('/api/moderator/assign', methods=['POST'])
def assign_external_moderator():
    """Assign a paper to external moderator for moderation."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    subject = request.form.get('subject')
    class_name = request.form.get('class_name')
    moderator_id = request.form.get('moderator_id')
    
    conn = get_db()
    moderator = conn.execute("SELECT * FROM external_moderators WHERE id = ? AND status = 'approved'",
                             (moderator_id,)).fetchone()
    if not moderator:
        conn.close()
        return jsonify({'error': 'Invalid or unapproved moderator'}), 400
    
    access_code = ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))
    season = session.get('session_season', '')
    
    conn.execute("""INSERT INTO moderation_assignments 
                    (subject, class_name, moderator_id, moderator_email, access_code, assigned_by, status, assigned_at, season)
                    VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                 (subject, class_name, moderator_id, moderator['email'], access_code, session['user'], datetime.now().isoformat(), season))
    
    # Update moderation status
    conn.execute("""INSERT OR REPLACE INTO moderation 
                    (subject, class_name, original_teacher, assigned_moderator, code, status, submitted_at)
                    VALUES (?, ?, ?, ?, ?, 'pending_moderation', ?)""",
                 (subject, class_name, session['user'], moderator['name'], access_code, datetime.now().isoformat()))
    conn.commit()
    conn.close()
    
    # Send email
    email_result = send_moderation_email(moderator['email'], moderator['name'], subject, access_code)
    
    return jsonify({
        'success': True, 
        'message': f"Assigned to {moderator['name']}",
        'code': access_code,
        'email_status': email_result.get('message', 'Email sent')
    })


# --- EXTERNAL MODERATOR PORTAL ---

@app.route('/mod-portal', methods=['GET', 'POST'])
def external_moderator_portal():
    """Separate portal for external moderators."""
    error = None
    
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        code = request.form.get('code', '').strip().upper()
        
        conn = get_db()
        assignment = conn.execute("""SELECT ma.*, em.name as moderator_name 
                                     FROM moderation_assignments ma 
                                     JOIN external_moderators em ON ma.moderator_id = em.id
                                     WHERE ma.moderator_email = ? AND ma.access_code = ? AND ma.status = 'pending'""",
                                  (email, code)).fetchone()
        
        if assignment:
            session['mod_portal_auth'] = True
            session['mod_portal_email'] = email
            session['mod_portal_assignment_id'] = assignment['id']
            session['mod_portal_subject'] = assignment['subject']
            session['mod_portal_class'] = assignment['class_name']
            session['mod_portal_name'] = assignment['moderator_name']
            
            # Get season from assignment, or fallback to marks table if missing
            # sqlite3.Row doesn't have .get(), so access by key or convert to dict
            try:
                season = assignment['season']
            except (IndexError, KeyError):
                season = None
                
            if not season:
                marks_season = conn.execute("SELECT season FROM marks WHERE subject=? AND class_name=? LIMIT 1",
                                            (assignment['subject'], assignment['class_name'])).fetchone()
                season = marks_season['season'] if marks_season else ''
            
            session['mod_portal_season'] = season
            
            conn.execute("UPDATE moderation_assignments SET status = 'active' WHERE id = ?", (assignment['id'],))
            conn.commit()
            conn.close()
            return redirect(url_for('moderator_portal_edit'))
        else:
            conn.close()
            error = "Invalid email or access code"
    
    return render_template('index.html', view='mod_portal_login', error=error)


@app.route('/mod-portal/edit', methods=['GET', 'POST'])
def moderator_portal_edit():
    """External moderator marks editing view."""
    if not session.get('mod_portal_auth'):
        return redirect(url_for('external_moderator_portal'))
    
    subject = session.get('mod_portal_subject')
    class_name = session.get('mod_portal_class')
    moderator_name = session.get('mod_portal_name')
    season = session.get('mod_portal_season', '')
    
    # Get questions and students
    questions = get_questions_for_tab(subject, class_name, 'internal')
    if not questions:
        questions = get_questions_from_pattern()
    
    df_stu = get_df('student.xlsx')
    if df_stu is not None:
        df_stu = normalize_columns(df_stu)
    all_students = df_stu[df_stu['Class'] == class_name].to_dict('records') if df_stu is not None else []
    
    # Normalize Roll Nos in student list to ensure they match cache keys (which are split('.')[0])
    for s in all_students:
        s['Roll_No'] = str(s['Roll_No']).split('.')[0]
    
    # Load teacher-entered marks for this season
    marks_cache = {}
    marks_df = load_marks_from_db(subject, class_name, season)
    if marks_df is not None:
        for _, row in marks_df.iterrows():
            r_no = str(row['Roll_No']).split('.')[0]
            for col in marks_df.columns:
                if col not in ['Roll_No', 'Student_Name']:
                    marks_cache[f"m_{r_no}_{col}"] = row[col]
    
    return render_template('index.html', view='mod_portal_edit',
                           subject=subject, class_name=class_name,
                           moderator_name=moderator_name,
                           questions=questions, students=all_students,
                           marks_cache=marks_cache)


@app.route('/mod-portal/finalize', methods=['POST'])
def moderator_portal_finalize():
    """Finalize moderation from external moderator portal."""
    if not session.get('mod_portal_auth'):
        return redirect(url_for('moderator_portal'))
    
    subject = session.get('mod_portal_subject')
    class_name = session.get('mod_portal_class')
    assignment_id = session.get('mod_portal_assignment_id')
    moderator_name = session.get('mod_portal_name')
    season = session.get('mod_portal_season', '')  # Get season from when assignment was made
    
    # Get questions
    questions = get_questions_for_tab(subject, class_name, 'internal')
    if not questions:
        questions = get_questions_from_pattern()
    
    df_stu = get_df('student.xlsx')
    if df_stu is not None:
        df_stu = normalize_columns(df_stu)
    students = df_stu[df_stu['Class'] == class_name].to_dict('records') if df_stu is not None else []
    
    # Collect marks
    marks_data = []
    for std in students:
        r_no = str(std['Roll_No']).split('.')[0]
        row_marks = {'Roll_No': r_no, 'Student_Name': std.get('Student_Name', '')}
        for q in questions:
            val = request.form.get(f"m_{r_no}_{q['id']}", '')
            row_marks[q['id']] = float(val) if val else None
        marks_data.append(row_marks)
    
    marks_df = pd.DataFrame(marks_data)
    # Moderator works on internal tab marks
    save_marks_to_db(subject, class_name, marks_df, is_final=1, season=season, tab_type='internal')
    
    # Also save to student_marks_history for long-term records
    conn = get_db()
    semester = get_subject_semester(subject, class_name)
    for _, row in marks_df.iterrows():
        marks_json = json.dumps({k: v for k, v in row.items() if k not in ['Roll_No', 'Student_Name'] and v is not None})
        total = sum(v for k, v in row.items() if k not in ['Roll_No', 'Student_Name'] and isinstance(v, (int, float)) and v is not None)
        conn.execute("""INSERT OR REPLACE INTO student_marks_history 
            (roll_no, student_name, subject, class_name, semester, season, exam_type, marks_data, total_marks, entered_by, finalized_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (str(row['Roll_No']), row.get('Student_Name', ''), subject, class_name, semester, season, 'moderated', marks_json, total, moderator_name, datetime.now().isoformat()))
    
    # Update statuses
    conn.execute("UPDATE moderation_assignments SET status = 'completed', completed_at = ? WHERE id = ?",
                 (datetime.now().isoformat(), assignment_id))
    conn.execute("UPDATE moderation SET status = 'finalized', finalized_at = ?, finalized_by = ? WHERE subject = ? AND class_name = ?",
                 (datetime.now().isoformat(), moderator_name, subject, class_name))
    
    # Create notification for teacher
    mod_record = conn.execute("SELECT original_teacher FROM moderation WHERE subject=? AND class_name=?", (subject, class_name)).fetchone()
    if mod_record and mod_record['original_teacher']:
        conn.execute("""INSERT INTO teacher_notifications (teacher, subject, class_name, message, notification_type, created_at)
                       VALUES (?,?,?,?,?,?)""",
                     (mod_record['original_teacher'], subject, class_name, 
                      f"Moderation completed by {moderator_name}. Click 'View Changes' to see what was modified.",
                      'success', datetime.now().isoformat()))
    
    conn.commit()
    conn.close()
    
    # Clear session
    session.pop('mod_portal_auth', None)
    session.pop('mod_portal_email', None)
    session.pop('mod_portal_assignment_id', None)
    session.pop('mod_portal_subject', None)
    session.pop('mod_portal_class', None)
    session.pop('mod_portal_name', None)
    session.pop('mod_portal_season', None)
    
    return redirect(url_for('external_moderator_portal'))


@app.route('/mod-portal/logout')
def moderator_portal_logout():
    """Logout from external moderator portal."""
    session.pop('mod_portal_auth', None)
    session.pop('mod_portal_email', None)
    session.pop('mod_portal_assignment_id', None)
    session.pop('mod_portal_subject', None)
    session.pop('mod_portal_class', None)
    session.pop('mod_portal_name', None)
    return redirect(url_for('external_moderator_portal'))


@app.route('/admin', methods=['GET', 'POST'])
def admin_login():
    """Separate admin login page."""
    error = None
    
    # If already logged in as admin, go to dashboard
    if is_admin_session():
        return redirect(url_for('admin_dashboard'))
    
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        if verify_admin(username, password):
            session['admin_logged_in'] = True
            session['admin_user'] = username
            return redirect(url_for('admin_dashboard'))
        else:
            error = "Invalid username or password"
    
    return render_template('index.html', view='admin_login', error=error)


@app.route('/admin/dashboard')
def admin_dashboard():
    """Admin dashboard - only accessible after admin login."""
    if not is_admin_session():
        return redirect(url_for('admin_login'))
    
    conn = get_db()
    pending = conn.execute("""SELECT m.*, v.verifier1, v.verifier2, v.verifier1_status, v.verifier2_status 
                              FROM moderation m LEFT JOIN verification v 
                              ON m.subject = v.subject AND m.class_name = v.class_name
                              WHERE m.status IN ('pending_verification', 'pending_moderation', 'final')
                              ORDER BY m.submitted_at DESC""").fetchall()
    workload = conn.execute("SELECT * FROM verifier_workload ORDER BY task_count ASC").fetchall()
    # Fetch ALL verification logs for admin view
    all_logs = conn.execute("""SELECT * FROM verification_logs ORDER BY created_at DESC LIMIT 100""").fetchall()
    # Pending moderator approvals
    pending_moderators = conn.execute("SELECT * FROM external_moderators WHERE status = 'pending' ORDER BY created_at DESC").fetchall()
    conn.close()
    
    admin_config = get_admin_config()
    
    return render_template('index.html', view='admin_panel', 
                           user=session.get('admin_user', 'Admin'),
                           pending=[dict(r) for r in pending],
                           workload=[dict(r) for r in workload],
                           all_logs=[dict(r) for r in all_logs],
                           pending_moderators=[dict(r) for r in pending_moderators],
                           all_faculty=get_all_faculty(),
                           admin_email=admin_config.get('email', ''))


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_logged_in', None)
    session.pop('admin_user', None)
    return redirect(url_for('admin_login'))


@app.route('/admin/request_reset', methods=['POST'])
def admin_request_reset():
    """Request password reset - generates verification code."""
    email = request.form.get('email')
    
    config = get_admin_config()
    
    # Check if email matches stored email
    if not config.get('email'):
        return jsonify({'error': 'No email configured. Please contact support.'}), 400
    
    if email != config['email']:
        return jsonify({'error': 'Email does not match registered email.'}), 400
    
    # Generate reset code
    code = generate_reset_code()
    config['reset_code'] = code
    config['reset_code_expiry'] = (datetime.now().isoformat())
    save_admin_config(config)
    
    # In production, send email here. For now, return the code.
    # TODO: Integrate with actual email service
    return jsonify({
        'success': True, 
        'message': f'Verification code sent to {email}',
        'code': code  # Remove this in production - only for testing!
    })


@app.route('/admin/reset_password', methods=['POST'])
def admin_reset_password():
    """Reset password using verification code."""
    code = request.form.get('code')
    new_password = request.form.get('new_password')
    
    config = get_admin_config()
    
    if config.get('reset_code') != code:
        return jsonify({'error': 'Invalid verification code.'}), 400
    
    # Update password
    config['password'] = new_password
    config['reset_code'] = None
    config['reset_code_expiry'] = None
    save_admin_config(config)
    
    return jsonify({'success': True, 'message': 'Password updated successfully!'})


@app.route('/admin/update_email', methods=['POST'])
def admin_update_email():
    """Update admin email for password reset."""
    if not is_admin_session():
        return jsonify({'error': 'Unauthorized'}), 403
    
    email = request.form.get('email')
    config = get_admin_config()
    config['email'] = email
    save_admin_config(config)
    
    return jsonify({'success': True, 'message': f'Email updated to {email}'})


@app.route('/admin/change_password', methods=['POST'])
def admin_change_password():
    """Change password while logged in."""
    if not is_admin_session():
        return jsonify({'error': 'Unauthorized'}), 403
    
    current_password = request.form.get('current_password')
    new_password = request.form.get('new_password')
    
    config = get_admin_config()
    
    if config['password'] != current_password:
        return jsonify({'error': 'Current password is incorrect.'}), 400
    
    config['password'] = new_password
    save_admin_config(config)
    
    return jsonify({'success': True, 'message': 'Password changed successfully!'})


@app.route('/admin/moderator/approve', methods=['POST'])
def admin_approve_moderator():
    """Approve a pending moderator."""
    if not is_admin_session():
        return jsonify({'error': 'Unauthorized'}), 403
    
    mod_id = request.form.get('moderator_id')
    conn = get_db()
    conn.execute("""UPDATE external_moderators 
                    SET status = 'approved', approved_by = ?, approved_at = ?
                    WHERE id = ?""",
                 (session.get('admin_user', 'Admin'), datetime.now().isoformat(), mod_id))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': 'Moderator approved'})


@app.route('/admin/moderator/reject', methods=['POST'])
def admin_reject_moderator():
    """Reject a pending moderator."""
    if not is_admin_session():
        return jsonify({'error': 'Unauthorized'}), 403
    
    mod_id = request.form.get('moderator_id')
    conn = get_db()
    conn.execute("UPDATE external_moderators SET status = 'rejected' WHERE id = ?", (mod_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': 'Moderator rejected'})


@app.route('/admin/assign_verifiers', methods=['POST'])
def assign_verifiers():
    if not is_admin(session.get('user')): return jsonify({'error': 'Unauthorized'}), 403
    
    subject = request.form.get('subject')
    class_name = request.form.get('class_name')
    original_teacher = request.form.get('original_teacher')
    
    # Get 2 least-loaded verifiers (excluding original teacher)
    verifiers = get_least_loaded_verifiers(original_teacher, 2)
    
    if len(verifiers) < 2:
        return jsonify({'error': 'Not enough faculty available for verification'}), 400
    
    conn = get_db()
    # Check if already assigned
    existing = conn.execute("SELECT * FROM verification WHERE subject=? AND class_name=?", 
                           (subject, class_name)).fetchone()
    if existing:
        return jsonify({'error': 'Verifiers already assigned'}), 400
    
    conn.execute("""INSERT INTO verification (subject, class_name, original_teacher, verifier1, verifier2, created_at)
                    VALUES (?,?,?,?,?,?)""",
                 (subject, class_name, original_teacher, verifiers[0], verifiers[1], datetime.now().isoformat()))
    
    # Update moderation status
    conn.execute("UPDATE moderation SET status='pending_verification' WHERE subject=? AND class_name=?",
                 (subject, class_name))
    conn.commit()
    conn.close()
    
    # Increment workload
    increment_verifier_workload(verifiers)
    
    return jsonify({'success': True, 'verifier1': verifiers[0], 'verifier2': verifiers[1]})


@app.route('/verification')
def verification_portal():
    if 'user' not in session: return redirect(url_for('index'))
    user = session['user']
    
    conn = get_db()
    # Get tasks assigned to this user
    my_tasks = conn.execute("""SELECT v.*, m.original_teacher FROM verification v
                               JOIN moderation m ON v.subject = m.subject AND v.class_name = m.class_name
                               WHERE (v.verifier1 = ? AND v.verifier1_status = 'pending')
                                  OR (v.verifier2 = ? AND v.verifier2_status = 'pending')""",
                            (user, user)).fetchall()
    
    # Get completed verifications
    completed = conn.execute("""SELECT v.* FROM verification v
                                WHERE (v.verifier1 = ? AND v.verifier1_status = 'completed')
                                   OR (v.verifier2 = ? AND v.verifier2_status = 'completed')""",
                             (user, user)).fetchall()
    conn.close()
    
    return render_template('index.html', view='verification_portal', user=user,
                           my_tasks=[dict(r) for r in my_tasks],
                           completed=[dict(r) for r in completed])


@app.route('/verification/view/<subject>/<class_name>')
def verification_view(subject, class_name):
    if 'user' not in session: return redirect(url_for('index'))
    user = session['user']
    
    # Check if user is assigned to this verification
    ver_status = get_verification_status(subject, class_name)
    if not ver_status or (ver_status['verifier1'] != user and ver_status['verifier2'] != user):
        return "Unauthorized", 403
    
    # Load marks
    saved_df = load_marks_from_db(subject, class_name)
    marks_cache = {}
    if saved_df is not None:
        for _, row in saved_df.iterrows():
            r_no = str(row['Roll_No']).split('.')[0]
            for col in saved_df.columns:
                if col not in ['Roll_No', 'Student_Name']:
                    marks_cache[f"m_{r_no}_{col}"] = row[col]
    
    questions = get_questions_from_pattern()
    df_stu = get_df('student.xlsx')
    if df_stu is not None: df_stu = normalize_columns(df_stu)
    students = df_stu[df_stu['Class'] == class_name][['Roll_No', 'Student_Name']].to_dict('records')
    
    # Get existing logs
    logs = get_verification_logs(subject, class_name)
    my_logs = [l for l in logs if l['verifier'] == user]
    
    return render_template('index.html', view='verification_view', user=user,
                           subject=subject, class_name=class_name,
                           questions=questions, students=students, marks_cache=marks_cache,
                           ver_status=ver_status, logs=logs, my_logs=my_logs)


@app.route('/verification/add_log', methods=['POST'])
def add_verification_log():
    if 'user' not in session: return jsonify({'error': 'Unauthorized'}), 403
    
    subject = request.form.get('subject')
    class_name = request.form.get('class_name')
    roll_no = request.form.get('roll_no')
    question_id = request.form.get('question_id')
    issue_type = request.form.get('issue_type')
    description = request.form.get('description')
    
    conn = get_db()
    conn.execute("""INSERT INTO verification_logs (subject, class_name, verifier, roll_no, question_id, issue_type, description, created_at)
                    VALUES (?,?,?,?,?,?,?,?)""",
                 (subject, class_name, session['user'], roll_no, question_id, issue_type, description, datetime.now().isoformat()))
    conn.commit()
    conn.close()
    
    return jsonify({'success': True})


@app.route('/verification/complete', methods=['POST'])
def complete_verification():
    if 'user' not in session: return jsonify({'error': 'Unauthorized'}), 403
    user = session['user']
    
    subject = request.form.get('subject')
    class_name = request.form.get('class_name')
    
    conn = get_db()
    ver = conn.execute("SELECT * FROM verification WHERE subject=? AND class_name=?", (subject, class_name)).fetchone()
    
    if ver:
        if ver['verifier1'] == user:
            conn.execute("UPDATE verification SET verifier1_status='completed' WHERE subject=? AND class_name=?", (subject, class_name))
        elif ver['verifier2'] == user:
            conn.execute("UPDATE verification SET verifier2_status='completed' WHERE subject=? AND class_name=?", (subject, class_name))
        
        # Check if both completed
        updated = conn.execute("SELECT * FROM verification WHERE subject=? AND class_name=?", (subject, class_name)).fetchone()
        if updated['verifier1_status'] == 'completed' and updated['verifier2_status'] == 'completed':
            conn.execute("UPDATE verification SET completed_at=? WHERE subject=? AND class_name=?", 
                        (datetime.now().isoformat(), subject, class_name))
            conn.execute("UPDATE moderation SET status='verified' WHERE subject=? AND class_name=?", (subject, class_name))
        
        conn.commit()
    conn.close()
    
    return redirect(url_for('verification_portal'))


# Old internal moderator routes removed - external moderator system at /mod-portal


# Old internal moderator routes removed - external moderator system at /mod-portal


@app.route('/api/student/history', methods=['GET'])
def get_student_history():
    """Get complete marks history for a student across all subjects and seasons."""
    if not is_admin_session():
        return jsonify({'error': 'Admin access required'}), 403
    
    roll_no = request.args.get('roll_no', '').strip()
    semester = request.args.get('semester', '').strip()
    
    if not roll_no:
        return jsonify({'error': 'Roll number required'}), 400
    
    conn = get_db()
    query = "SELECT * FROM student_marks_history WHERE roll_no=?"
    params = [roll_no]
    
    if semester and semester.lower() != 'all':
        query += " AND semester=?"
        params.append(semester)
        
    query += " ORDER BY season DESC, subject"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    
    if not rows:
        return jsonify({'history': [], 'message': 'No records found for this student'})
    
    history = []
    for row in rows:
        # Parse marks_data JSON to show detailed marks
        marks_detail = {}
        if row['marks_data']:
            try:
                marks_detail = json.loads(row['marks_data'])
            except:
                pass
        
        history.append({
            'roll_no': row['roll_no'],
            'student_name': row['student_name'],
            'subject': row['subject'],
            'class_name': row['class_name'],
            'semester': row['semester'],
            'season': row['season'],
            'exam_type': row['exam_type'],
            'total_marks': row['total_marks'],
            'max_marks': row['max_marks'],
            'marks_detail': marks_detail,  # Individual question marks
            'finalized_at': row['finalized_at'],
            'entered_by': row['entered_by']
        })
    
    return jsonify({'history': history})


@app.route('/api/copo-subjects', methods=['GET'])
def api_copo_subjects():
    """Get list of subjects available in copo.xlsx."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    subjects = get_copo_subjects()
    return jsonify({
        'subjects': [s['name'] for s in subjects],
        'total': len(subjects)
    })


@app.route('/api/set-copo-subject', methods=['POST'])
def set_copo_subject():
    """Set the selected CO-PO subject for the current session."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    data = request.get_json() or request.form
    copo_subject = data.get('copo_subject', '')
    
    session['copo_subject'] = copo_subject
    
    return jsonify({
        'success': True,
        'message': f'CO-PO subject set to: {copo_subject}',
        
        'copo_subject': copo_subject
    })


@app.route('/api/confirm-marks', methods=['POST'])
def confirm_marks():
    """Teacher confirms marks - makes them visible to admin for ATKT dashboard."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    try:
        data = request.get_json() or request.form
        subject = data.get('subject', '')
        class_name = data.get('class_name', '')
        
        if not subject or not class_name:
            return jsonify({'error': 'Subject and class required'}), 400
        
        conn = get_db()
        user = session['user']
        
        # Check if moderation record exists
        mod = conn.execute("SELECT * FROM moderation WHERE subject=? AND class_name=?", 
                           (subject, class_name)).fetchone()
        
        if mod:
            # Update existing record
            conn.execute("""UPDATE moderation SET is_confirmed = 1, submitted_at = ?
                           WHERE subject = ? AND class_name = ?""",
                        (datetime.now().isoformat(), subject, class_name))
        else:
            # Create new moderation record with verified status
            conn.execute("""INSERT INTO moderation (subject, class_name, original_teacher, status, is_confirmed, submitted_at)
                           VALUES (?, ?, ?, 'confirmed', 1, ?)""",
                        (subject, class_name, user, datetime.now().isoformat()))
        
        # Get current season
        current_season = session.get('session_season', '')
        
        # Check if marks data is included in request (from form)
        # This allows confirm to also save marks in one step
        marks_from_form = {}
        for key, value in request.form.items():
            if key.startswith('m_'):
                # Format: m_ROLLNO_QUESTIONID
                parts = key[2:].split('_', 1)
                if len(parts) == 2:
                    roll_no, q_id = parts
                    if roll_no not in marks_from_form:
                        marks_from_form[roll_no] = {}
                    try:
                        marks_from_form[roll_no][q_id] = float(value) if value else 0
                    except ValueError:
                        marks_from_form[roll_no][q_id] = 0
        
        # If marks data found in form, save it first
        if marks_from_form:
            # Get student names from student.xlsx
            df_stu = get_df('student.xlsx')
            if df_stu is not None:
                df_stu = normalize_columns(df_stu)
            
            # Delete old marks and insert new
            conn.execute("DELETE FROM marks WHERE subject=? AND class_name=? AND season=?", 
                        (subject, class_name, current_season))
            
            for roll_no, marks in marks_from_form.items():
                # Get student name
                student_name = ''
                if df_stu is not None:
                    match = df_stu[df_stu['Roll_No'].astype(str) == str(roll_no)]
                    if not match.empty:
                        student_name = match.iloc[0].get('Student_Name', '')
                
                marks_data = json.dumps(marks)
                conn.execute("""INSERT INTO marks (subject, class_name, roll_no, student_name, marks_data, is_final, updated_at, season) 
                               VALUES (?,?,?,?,?,?,?,?)""",
                            (subject, class_name, roll_no, student_name, marks_data, 1, datetime.now().isoformat(), current_season))
            conn.commit()
        
        # Now load marks from database (either just saved or previously saved)
        marks_df = load_marks_from_db(subject, class_name, current_season)
        
        # If no marks found with season, try without season filter
        if marks_df is None or marks_df.empty:
            marks_df = load_marks_from_db(subject, class_name)
        if marks_df is not None and not marks_df.empty:
            semester = get_subject_semester(subject, class_name)
            # Default semester to 1 if not specified
            if not semester or semester == '':
                semester = '1'
            # Use session_season to ensure consistency with submit_data
            season = session.get('session_season') or session.get('season') or f"{datetime.now().year} {'Summer' if datetime.now().month < 7 else 'Winter'}"
            
            for _, row in marks_df.iterrows():
                # Extract Roll No - use direct column access since load_marks_from_db sets 'Roll_No'
                roll_no = ''
                student_name = ''
                
                if 'Roll_No' in row.index:
                    roll_no = str(row['Roll_No']).strip()
                if 'Student_Name' in row.index:
                    student_name = str(row['Student_Name']).strip()
                
                # Skip invalid rows
                if not roll_no or roll_no == 'nan':
                    continue
                    
                # Clean marks data - exclude Roll_No and Student_Name columns
                marks_data = {}
                total = 0
                for k in row.index:
                    if k not in ['Roll_No', 'Student_Name']:
                        v = row[k]
                        # Handle NaN/None
                        if pd.isna(v): 
                            v = 0
                        marks_data[k] = v
                        if isinstance(v, (int, float)):
                            total += v
                
                conn.execute("""INSERT OR REPLACE INTO student_marks_history 
                               (roll_no, student_name, subject, class_name, semester, season, exam_type, marks_data, total_marks, entered_by, finalized_at)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                            (roll_no, student_name, subject, class_name, semester, season, 'marks',
                             json.dumps(marks_data), total, user, datetime.now().isoformat()))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Marks confirmed! Admin can now see these in ATKT dashboard.'
        })
    except Exception as e:
        print(f"Error in confirm_marks: {e}")
        return jsonify({'error': f"Server Error: {str(e)}"}), 500


@app.route('/api/admin/atkt-students', methods=['GET'])
def get_atkt_students():
    """Get all failed students across all subjects."""
    try:
        if not is_admin_session():
            return jsonify({'error': 'Admin access required'}), 403
        
        threshold = float(request.args.get('threshold', 40))
        
        conn = get_db()
        
        # Get confirmed subjects (where teacher or moderator has confirmed)
        confirmed_subjects = conn.execute("""SELECT DISTINCT subject, class_name FROM moderation 
                                            WHERE is_confirmed = 1""").fetchall()
        confirmed_list = [(r['subject'], r['class_name']) for r in confirmed_subjects]
        
        # Get all marks from confirmed subjects only
        rows = conn.execute("""SELECT * FROM student_marks_history 
                            WHERE exam_type IN ('marks', 'moderated', 'internal')
                            ORDER BY subject, roll_no""").fetchall()
        conn.close()
        
        # Filter to only confirmed subjects
        confirmed_rows = [r for r in rows if (r['subject'], r['class_name']) in confirmed_list]
        
        # Process to find failed students
        atkt_students = []
        subjects_set = set()
        
        for row in confirmed_rows:
            # Skip invalid rows
            if not row['roll_no'] or not row['student_name']:
                continue
                
            try:
                total = float(row['total_marks']) if row['total_marks'] is not None else 0.0
                max_marks = float(row['max_marks']) if row['max_marks'] is not None else 100.0
            except (ValueError, TypeError):
                total = 0.0
                max_marks = 100.0
            
            # Calculate percentage or use threshold directly
            passing = threshold
            
            if total < passing:
                shortfall = passing - total
                atkt_students.append({
                    'roll_no': row['roll_no'],
                    'student_name': row['student_name'],
                    'subject': row['subject'],
                    'class_name': row['class_name'],
                    'total_marks': round(total, 1),
                    'passing_threshold': passing,
                    'shortfall': round(shortfall, 1),
                    'can_pass_with_grace': shortfall <= 10
                })
                subjects_set.add(row['subject'])
        
        # Get unique subjects that have ATKT students
        subjects = sorted(list(subjects_set))
        
        return jsonify({
            'atkt_students': atkt_students,
            'subjects': subjects,
            'total_atkt': len(atkt_students),
            'threshold': threshold
        })
    except Exception as e:
        print(f"Error in get_atkt_students: {e}")
        return jsonify({'error': f"Server Error: {str(e)}"}), 500


@app.route('/api/admin/atkt-whatif', methods=['GET'])
def atkt_whatif():
    """Analyze which students would pass with grace marks in a specific subject."""
    if not is_admin_session():
        return jsonify({'error': 'Admin access required'}), 403
    
    subject = request.args.get('subject', '')
    grace_marks = min(float(request.args.get('grace_marks', 0)), 10)  # Max 10
    threshold = float(request.args.get('threshold', 40))
    
    if not subject:
        return jsonify({'error': 'Subject required'}), 400
    
    conn = get_db()
    rows = conn.execute("""SELECT * FROM student_marks_history 
                          WHERE subject = ? AND exam_type IN ('marks', 'moderated', 'internal')
                          ORDER BY roll_no""", (subject,)).fetchall()
    conn.close()
    
    would_pass = []
    still_fail = []
    
    for row in rows:
        total = row['total_marks'] or 0
        passing = threshold
        
        if total < passing:
            # Currently failing
            new_total = total + grace_marks
            shortfall = passing - total
            
            student_data = {
                'roll_no': row['roll_no'],
                'student_name': row['student_name'],
                'current_marks': total,
                'after_grace': round(new_total, 1),
                'shortfall': round(shortfall, 1),
                'passing_threshold': passing
            }
            
            if new_total >= passing:
                student_data['status'] = 'would_pass'
                would_pass.append(student_data)
            else:
                student_data['status'] = 'still_fail'
                still_fail.append(student_data)
    
    return jsonify({
        'subject': subject,
        'grace_marks': grace_marks,
        'threshold': threshold,
        'would_pass': would_pass,
        'would_pass_count': len(would_pass),
        'still_fail': still_fail,
        'still_fail_count': len(still_fail)
    })


@app.route('/api/admin/apply-grace', methods=['POST'])
def apply_grace_marks():
    """Apply grace marks to students - updates database and notifies teacher."""
    if not is_admin_session():
        return jsonify({'error': 'Admin access required'}), 403
    
    data = request.get_json() or request.form
    subject = data.get('subject', '')
    grace_marks = min(float(data.get('grace_marks', 0)), 10)  # Max 10
    roll_numbers = data.get('roll_numbers', [])  # List of roll numbers to apply grace to
    reason = data.get('reason', 'Admin grace marks')
    
    if not subject:
        return jsonify({'error': 'Subject required'}), 400
    if not roll_numbers:
        return jsonify({'error': 'No students selected'}), 400
    if grace_marks < 1 or grace_marks > 10:
        return jsonify({'error': 'Grace marks must be between 1 and 10'}), 400
    
    # Handle if roll_numbers is a string (comma-separated)
    if isinstance(roll_numbers, str):
        roll_numbers = [r.strip() for r in roll_numbers.split(',')]
    
    conn = get_db()
    admin_user = session.get('admin_user', 'Admin')
    updated_students = []
    teacher_to_notify = set()
    
    for roll_no in roll_numbers:
        # Get current marks from student_marks_history
        row = conn.execute("""SELECT * FROM student_marks_history 
                             WHERE roll_no = ? AND subject = ?
                             ORDER BY id DESC LIMIT 1""", (roll_no, subject)).fetchone()
        
        if row:
            original_marks = row['total_marks'] or 0
            new_marks = original_marks + grace_marks
            class_name = row['class_name']
            student_name = row['student_name']
            
            # Update marks in student_marks_history
            # Parse existing marks_data and add grace_marks field (works for both SQLite and MySQL)
            existing_history_data = json.loads(row['marks_data']) if row['marks_data'] else {}
            existing_history_data['grace_marks'] = grace_marks
            conn.execute("""UPDATE student_marks_history 
                           SET total_marks = ?, marks_data = ?
                           WHERE roll_no = ? AND subject = ?""",
                        (new_marks, json.dumps(existing_history_data), roll_no, subject))
            
            # Update marks in main marks table if exists
            marks_row = conn.execute("""SELECT * FROM marks 
                                       WHERE roll_no = ? AND subject = ?""", (roll_no, subject)).fetchone()
            if marks_row:
                existing_data = json.loads(marks_row['marks_data']) if marks_row['marks_data'] else {}
                existing_data['grace_marks'] = grace_marks
                conn.execute("""UPDATE marks 
                               SET marks_data = ?, updated_at = ?
                               WHERE roll_no = ? AND subject = ?""",
                            (json.dumps(existing_data), datetime.now().isoformat(), roll_no, subject))
            
            # Log the grace marks
            conn.execute("""INSERT INTO grace_marks_log 
                           (roll_no, student_name, subject, class_name, original_marks, grace_marks, new_marks, applied_by, reason, applied_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (roll_no, student_name, subject, class_name, original_marks, grace_marks, new_marks, admin_user, reason, datetime.now().isoformat()))
            
            updated_students.append({
                'roll_no': roll_no,
                'student_name': student_name,
                'original_marks': original_marks,
                'grace_marks': grace_marks,
                'new_marks': new_marks
            })
            
            # Find teacher to notify
            mod_row = conn.execute("SELECT original_teacher FROM moderation WHERE subject = ? AND class_name = ?", 
                                  (subject, class_name)).fetchone()
            if mod_row and mod_row['original_teacher']:
                teacher_to_notify.add((mod_row['original_teacher'], class_name))
    
    # Send notifications to teachers
    for teacher, class_name in teacher_to_notify:
        student_list = ', '.join([s['roll_no'] for s in updated_students])
        conn.execute("""INSERT INTO teacher_notifications 
                       (teacher, subject, class_name, message, notification_type, created_at)
                       VALUES (?,?,?,?,?,?)""",
                    (teacher, subject, class_name, 
                     f"Grace marks ({grace_marks}) applied by Admin to students: {student_list}. Reason: {reason}",
                     'warning', datetime.now().isoformat()))
    
    conn.commit()
    conn.close()
    
    return jsonify({
        'success': True,
        'message': f'Grace marks applied to {len(updated_students)} students',
        'updated_students': updated_students,
        'grace_marks': grace_marks
    })


@app.route('/api/admin/grace-log', methods=['GET'])
def get_grace_log():
    """Get log of all grace marks applications."""
    if not is_admin_session():
        return jsonify({'error': 'Admin access required'}), 403
    
    conn = get_db()
    rows = conn.execute("""SELECT * FROM grace_marks_log ORDER BY applied_at DESC LIMIT 100""").fetchall()
    conn.close()
    
    logs = [dict(row) for row in rows]
    return jsonify({'logs': logs, 'total': len(logs)})


@app.route('/api/final-marks', methods=['GET'])
def get_final_marks():
    """Get final marks for a subject - shows current state after all modifications."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    subject = request.args.get('subject', '')
    class_name = request.args.get('class_name', '')
    
    if not subject or not class_name:
        return jsonify({'error': 'Subject and class required'}), 400
    
    conn = get_db()
    
    # Get marks from the main marks table
    marks_rows = conn.execute("""SELECT * FROM marks 
                                WHERE subject = ? AND class_name = ?
                                ORDER BY roll_no""", (subject, class_name)).fetchall()
    
    # Get moderation status
    mod_status = conn.execute("""SELECT * FROM moderation 
                                WHERE subject = ? AND class_name = ?""", 
                              (subject, class_name)).fetchone()
    
    # Get grace marks applied
    grace_rows = conn.execute("""SELECT roll_no, SUM(grace_marks) as total_grace 
                                FROM grace_marks_log 
                                WHERE subject = ? AND class_name = ?
                                GROUP BY roll_no""", (subject, class_name)).fetchall()
    conn.close()
    
    grace_map = {row['roll_no']: row['total_grace'] for row in grace_rows}
    
    # Determine current status/source
    status = 'draft'
    last_modified_by = 'Teacher'
    if mod_status:
        status = mod_status['status'] or 'draft'
        if status == 'finalized' and mod_status['finalized_by']:
            last_modified_by = f"Moderator ({mod_status['finalized_by']})"
        elif status == 'verified':
            last_modified_by = 'Verifier'
        elif status == 'pending_moderation':
            last_modified_by = 'Teacher (pending moderation)'
        elif status == 'pending_verification':
            last_modified_by = 'Teacher (pending verification)'
    
    # Check for grace marks
    if grace_map:
        last_modified_by += ' + Admin Grace'
    
    # Build results
    students = []
    for row in marks_rows:
        marks_data = json.loads(row['marks_data']) if row['marks_data'] else {}
        
        # Calculate total
        total = sum(v for v in marks_data.values() if isinstance(v, (int, float)))
        
        # Add grace if applied
        grace = grace_map.get(row['roll_no'], 0)
        if grace:
            total += grace
        
        students.append({
            'roll_no': row['roll_no'],
            'student_name': row['student_name'],
            'marks_data': marks_data,
            'total': round(total, 1),
            'grace_marks': grace,
            'is_final': row['is_final']
        })
    
    return jsonify({
        'subject': subject,
        'class_name': class_name,
        'status': status,
        'last_modified_by': last_modified_by,
        'students': students,
        'total_students': len(students)
    })


@app.route('/api/moderation/comparison', methods=['GET'])
def get_moderation_comparison():
    """Compare original marks with moderated marks to show differences."""
    if 'user' not in session:
        return jsonify({'error': 'Unauthorized'}), 403
    
    subject = request.args.get('subject', '')
    class_name = request.args.get('class_name', '')
    season = request.args.get('season', '')
    
    if not subject or not class_name:
        return jsonify({'error': 'Subject and class required'}), 400
    
    conn = get_db()
    
    # Get original marks (before moderation)
    original_rows = conn.execute("""SELECT * FROM original_marks 
                                   WHERE subject=? AND class_name=? AND (season=? OR ? = '')""",
                                  (subject, class_name, season, season)).fetchall()
    
    # Get current marks (after moderation)
    current_rows = conn.execute("""SELECT * FROM marks 
                                  WHERE subject=? AND class_name=? AND (season=? OR ? = '')""",
                                 (subject, class_name, season, season)).fetchall()
    conn.close()
    
    if not original_rows:
        return jsonify({'comparison': [], 'message': 'No original marks found'})
    
    # Build comparison data
    original_dict = {}
    for row in original_rows:
        original_dict[row['roll_no']] = {
            'student_name': row['student_name'],
            'marks': json.loads(row['marks_data']) if row['marks_data'] else {}
        }
    
    current_dict = {}
    for row in current_rows:
        current_dict[row['roll_no']] = {
            'student_name': row['student_name'],
            'marks': json.loads(row['marks_data']) if row['marks_data'] else {}
        }
    
    comparison = []
    for roll_no, orig in original_dict.items():
        curr = current_dict.get(roll_no, {'marks': {}})
        changes = []
        
        all_questions = set(orig['marks'].keys()) | set(curr['marks'].keys())
        for q in all_questions:
            orig_val = orig['marks'].get(q, 0) or 0
            curr_val = curr['marks'].get(q, 0) or 0
            if orig_val != curr_val:
                changes.append({
                    'question': q,
                    'original': orig_val,
                    'moderated': curr_val,
                    'diff': curr_val - orig_val
                })
        
        if changes:
            comparison.append({
                'roll_no': roll_no,
                'student_name': orig['student_name'],
                'changes': changes
            })
    
    return jsonify({'comparison': comparison, 'total_changed': len(comparison)})


@app.route('/submit_data', methods=['POST'])
def submit_data():
    form_data = request.form.to_dict(flat=False)
    action = form_data.get('btn_action', ['calculate'])[0]
    subject = form_data.get('subject', [''])[0]
    class_name = form_data.get('class_name', [''])[0]
    atkt_threshold = float(form_data.get('atkt_threshold', ['0'])[0] or 0)
    best_n_raw = form_data.get('best_n', [''])[0]
    best_n = int(best_n_raw) if best_n_raw and best_n_raw.strip() else None  # None = use all
    user = session.get('user')
    # Get active tab for proper marks isolation (internal/external/practical/marks)
    active_tab = form_data.get('active_tab', ['marks'])[0]
    
    df_stu = get_df('student.xlsx')
    if df_stu is not None: df_stu = normalize_columns(df_stu)
    
    df_pat = pd.read_excel(os.path.join(app.config['UPLOAD_FOLDER'], 'pattern.xlsx'), header=None)
    idx = -1
    for i, r in df_pat.iterrows():
        if "MAIN QUESTIONS" in str(r.values).upper(): idx = i; break
    if idx == -1: return "Error: Invalid pattern", 400
    
    q_main = df_pat.iloc[idx].tolist()
    q_co = df_pat.iloc[idx+1].tolist() if idx+1 < len(df_pat) else []
    q_sub = df_pat.iloc[idx+2].tolist() if idx+2 < len(df_pat) else []
    q_max = df_pat.iloc[idx+3].tolist() if idx+3 < len(df_pat) else []
    
    q_meta = {}; all_cos = set()
    for i in range(1, len(q_main)):
        if str(q_main[i]).lower() not in ['nan', 'total', '']:
            qid = f"{q_main[i]}-{q_sub[i] if i < len(q_sub) else ''}"
            co_raw = str(q_co[i]).strip() if i < len(q_co) and pd.notna(q_co[i]) else ""
            cos = [c.strip() for c in co_raw.replace('"', '').split(',')] if co_raw else []
            q_meta[qid] = {'max': float(q_max[i]) if i < len(q_max) and pd.notna(q_max[i]) else 0, 'co': cos}
            all_cos.update(cos)
    sorted_cos = sorted(list(all_cos))
    
    rolls = set()
    for k in form_data.keys():
        if k.startswith("m_"): rolls.add(k.split('_')[1])
    
    data_rows = []
    for roll in rolls:
        row = {'Roll_No': roll}
        rec = df_stu[df_stu['Roll_No'].astype(str) == roll] if df_stu is not None else pd.DataFrame()
        row['Student_Name'] = rec.iloc[0]['Student_Name'] if not rec.empty else "Unknown"
        for qid in q_meta:
            val = form_data.get(f"m_{roll}_{qid}", [''])[0]
            try: row[qid] = float(val) if val else 0.0
            except: row[qid] = 0.0
        data_rows.append(row)
    
    df_marks = pd.DataFrame(data_rows)
    
    season = session.get('session_season', '')
    
    if action == 'save_draft':
        save_marks_to_db(subject, class_name, df_marks, is_final=0, season=season, tab_type=active_tab)
        output = io.BytesIO(); df_marks.to_csv(output, index=False); output.seek(0)
        return send_file(output, download_name="Marks_Draft.csv", as_attachment=True, mimetype='text/csv')
    
    elif action == 'submit_final':
        # Save to working marks table
        save_marks_to_db(subject, class_name, df_marks, is_final=1, season=season, tab_type=active_tab)
        
        # Also save to student_marks_history for long-term records
        conn = get_db()
        semester = get_subject_semester(subject, class_name)
        # Default semester to 1 if not specified
        if not semester or semester == '':
            semester = '1'
        
        for _, row in df_marks.iterrows():
            if not row['Roll_No'] or str(row['Roll_No']).strip() == '':
                continue
                
            marks_data = json.dumps({k: v for k, v in row.items() if k not in ['Roll_No', 'Student_Name']})
            total = sum(v for k, v in row.items() if k not in ['Roll_No', 'Student_Name'] and isinstance(v, (int, float)))
            conn.execute("""INSERT OR REPLACE INTO student_marks_history 
                (roll_no, student_name, subject, class_name, semester, season, exam_type, marks_data, total_marks, entered_by, finalized_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (str(row['Roll_No']), row.get('Student_Name', ''), subject, class_name, semester, season, active_tab, marks_data, total, user, datetime.now().isoformat()))
        
        conn.execute("INSERT OR REPLACE INTO moderation (subject, class_name, original_teacher, status, submitted_at) VALUES (?,?,?,?,?)",
                     (subject, class_name, user, 'finalized', datetime.now().isoformat()))
        conn.commit(); conn.close()
        return redirect(url_for('index', subject=subject))
    
    elif action == 'submit_moderation':
        save_marks_to_db(subject, class_name, df_marks, is_final=0, season=season, tab_type=active_tab)
        
        # Save original marks for comparison after moderation
        conn = get_db()
        for _, row in df_marks.iterrows():
            marks_data = json.dumps({k: v for k, v in row.items() if k not in ['Roll_No', 'Student_Name']})
            conn.execute("""INSERT OR REPLACE INTO original_marks 
                (subject, class_name, season, roll_no, student_name, marks_data, saved_at)
                VALUES (?,?,?,?,?,?,?)""",
                (subject, class_name, season, str(row['Roll_No']), row.get('Student_Name', ''), marks_data, datetime.now().isoformat()))
        
        conn.execute("INSERT OR REPLACE INTO moderation (subject, class_name, original_teacher, status, submitted_at) VALUES (?,?,?,?,?)",
                     (subject, class_name, user, 'pending_moderation', datetime.now().isoformat()))
        conn.commit(); conn.close()
        return redirect(url_for('index', subject=subject))
    
    elif action == 'submit_verification':
        save_marks_to_db(subject, class_name, df_marks, is_final=0, season=season, tab_type=active_tab)
        conn = get_db()
        conn.execute("INSERT OR REPLACE INTO moderation (subject, class_name, original_teacher, status, submitted_at) VALUES (?,?,?,?,?)",
                     (subject, class_name, user, 'pending_verification', datetime.now().isoformat()))
        conn.commit(); conn.close()
        return redirect(url_for('index', subject=subject))

    # CALCULATE
    if not data_rows or df_marks.empty:
        return "Error: No marks data found", 400
    
    question_ids = list(q_meta.keys())
    medical_rolls = [str(r['Roll_No']) for r in data_rows if all(r.get(q, 0) == 0 for q in question_ids)]
    df_marks_calc = df_marks[~df_marks['Roll_No'].astype(str).isin(medical_rolls)]
    
    # Apply Best N selection if specified
    # Group subquestions by main question (Q1-a, Q1-b -> Q1)
    main_q_groups = {}
    for qid in q_meta:
        main_q = qid.split('-')[0] if '-' in qid else qid
        if main_q not in main_q_groups:
            main_q_groups[main_q] = []
        main_q_groups[main_q].append(qid)
    
    # Create a modified marks dataframe with Best N selection applied
    df_marks_best = df_marks_calc.copy()
    if best_n is not None:
        for _, row in df_marks_best.iterrows():
            for main_q, subqs in main_q_groups.items():
                if len(subqs) > best_n:
                    # Get marks for all subquestions of this main question
                    sub_marks = [(sq, row.get(sq, 0)) for sq in subqs]
                    # Sort by marks descending
                    sub_marks.sort(key=lambda x: x[1], reverse=True)
                    # Zero out marks not in top N (they won't be counted)
                    for i in range(best_n, len(sub_marks)):
                        df_marks_best.loc[df_marks_best['Roll_No'] == row['Roll_No'], sub_marks[i][0]] = 0
    
    # Recalculate co_max based on Best N if applied
    if best_n is not None:
        co_max = {}
        for co in sorted_cos:
            qs_for_co = [q for q, m in q_meta.items() if co in m['co']]
            total_max = 0
            for main_q, subqs in main_q_groups.items():
                subqs_in_co = [sq for sq in subqs if sq in qs_for_co]
                if subqs_in_co:
                    # Sum max marks of top N subquestions (or all if fewer)
                    sub_maxes = sorted([q_meta[sq]['max'] for sq in subqs_in_co], reverse=True)
                    total_max += sum(sub_maxes[:best_n])
            co_max[co] = total_max
    else:
        co_max = {co: sum(m['max'] for q, m in q_meta.items() if co in m['co']) for co in sorted_cos}
    
    co_stats = []
    for _, row in df_marks_best.iterrows():
        s = {'Roll_No': row['Roll_No'], 'Name': row['Student_Name']}
        for co in sorted_cos:
            qs = [q for q, m in q_meta.items() if co in m['co']]
            obt = sum(row.get(q, 0) for q in qs)
            passed = 1 if co_max.get(co, 0) > 0 and obt >= co_max[co] * 0.6 else 0
            s[f"{co}_Obt"], s[f"{co}_Max"], s[f"{co}_Pass"], s[f"{co}_PassInt"] = obt, co_max.get(co, 0), "Y" if passed else "N", passed
        co_stats.append(s)
    df_co = pd.DataFrame(co_stats) if co_stats else pd.DataFrame()
    
    total = len(df_marks_calc)
    summary = []; co_levels = {}
    for co in sorted_cos:
        passed = df_co[f"{co}_PassInt"].sum() if not df_co.empty and f"{co}_PassInt" in df_co.columns else 0
        pct = (passed / total * 100) if total > 0 else 0
        lvl = 3 if pct >= 70 else 2 if pct >= 60 else 1 if pct >= 50 else 0
        co_levels[co] = lvl
        summary.append({"CO": co, "Max": co_max[co], "Threshold": co_max[co]*0.6, "Passed": int(passed), "Total": total, "Medical": len(medical_rolls), "%Passed": round(pct, 2), "Level": lvl})
    
    # PO/PSO Calculation with detailed contribution breakdown
    po_data = []
    po_contributions = {}  # Detailed breakdown for transparency
    
    # Use selected COPO subject from session if available
    selected_copo_subject = session.get('copo_subject', '')
    if selected_copo_subject:
        df_copo = get_copo_for_subject(selected_copo_subject)
    else:
        df_copo = get_df('copo.xlsx')
    
    if df_copo is not None:
        df_copo = normalize_columns(df_copo)
        co_col = next((c for c in df_copo.columns if c.upper() in ['CO', 'X']), None)
        if co_col:
            df_copo.set_index(co_col, inplace=True)
            df_copo.index = [str(i).upper().replace(" ", "") for i in df_copo.index]
            po_cols = [c for c in df_copo.columns if "PO" in str(c).upper() or "PSO" in str(c).upper()]
            pr = {}
            for po in po_cols:
                num = den = 0
                contributions = []
                for co, lvl in co_levels.items():
                    cc = str(co).upper().replace(" ", "")
                    if cc in df_copo.index:
                        try:
                            weight = float(df_copo.loc[cc, po]) if pd.notna(df_copo.loc[cc, po]) else 0
                            if weight > 0:
                                contribution = lvl * weight
                                num += contribution
                                den += weight
                                contributions.append({
                                    'co': co,
                                    'level': lvl,
                                    'weight': weight,
                                    'contribution': contribution
                                })
                        except: pass
                weighted_avg = round(num/den, 2) if den > 0 else 0
                # Apply threshold for final level: ≥2.5 → 3, ≥1.5 → 2, else 1
                final_level = 3 if weighted_avg >= 2.5 else 2 if weighted_avg >= 1.5 else 1 if weighted_avg >= 0.5 else 0
                pr[po] = weighted_avg
                po_contributions[po] = {
                    'contributions': contributions,
                    'sum_weights': den,
                    'sum_contributions': num,
                    'weighted_avg': weighted_avg,
                    'final_level': final_level
                }
            po_data.append(pr)
    
    atkt = [{'Roll_No': r['Roll_No'], 'Name': r['Student_Name'], 'Total': sum(r.get(q, 0) for q in q_meta)} 
            for r in data_rows if atkt_threshold > 0 and sum(r.get(q, 0) for q in q_meta) < atkt_threshold]
    
    # Excel
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        wb = writer.book
        hf = wb.add_format({'bold': True, 'bg_color': '#2563eb', 'font_color': 'white', 'border': 1, 'align': 'center'})
        cf = wb.add_format({'border': 1, 'align': 'center'})
        tf = wb.add_format({'bold': True, 'font_size': 14, 'bg_color': '#1e40af', 'font_color': 'white', 'align': 'center', 'border': 2})
        sf = wb.add_format({'bold': True, 'bg_color': '#3b82f6', 'font_color': 'white', 'border': 1})
        lf = {3: wb.add_format({'bg_color': '#22c55e', 'font_color': 'white', 'bold': True, 'border': 1, 'align': 'center'}),
              2: wb.add_format({'bg_color': '#84cc16', 'font_color': 'white', 'bold': True, 'border': 1, 'align': 'center'}),
              1: wb.add_format({'bg_color': '#facc15', 'bold': True, 'border': 1, 'align': 'center'}),
              0: wb.add_format({'bg_color': '#ef4444', 'font_color': 'white', 'bold': True, 'border': 1, 'align': 'center'})}
        
        ws = wb.add_worksheet('Summary')
        ws.merge_range(0, 0, 0, 7, f'NBA ATTAINMENT - {session.get("session_year", "")} {session.get("session_season", "")}', tf)
        ws.merge_range(1, 0, 1, 7, f'{subject} | {class_name}', sf)
        r = 3
        sdf = pd.DataFrame(summary)
        for c, h in enumerate(sdf.columns): ws.write(r, c, h, hf); ws.set_column(c, c, 14)
        r += 1
        for _, row in sdf.iterrows():
            for c, h in enumerate(sdf.columns): ws.write(r, c, row[h], lf.get(row[h], cf) if h == 'Level' else cf)
            r += 1
        
        if po_data and po_contributions:
            # Get ordered list of PO/PSO columns
            po_cols_ordered = list(po_data[0].keys())
            num_po_cols = len(po_cols_ordered)
            
            # Section header for contribution breakdown
            r += 2
            ws.merge_range(r, 0, r, num_po_cols + 1, 'CO-PO/PSO Contribution Breakdown', tf)
            r += 1
            
            # Subheader explaining the formula
            formula_fmt = wb.add_format({'italic': True, 'font_size': 10, 'align': 'left', 'border': 0})
            ws.merge_range(r, 0, r, num_po_cols + 1, 'Formula: POj = Σ(CO_Level × Weight) / Σ(Weight)  |  Thresholds: ≥2.5→L3, ≥1.5→L2, ≥0.5→L1, <0.5→L0', formula_fmt)
            r += 1
            
            # Header row: CO | Level | PO1 | PO2 | ... | PSO1 | ...
            ws.write(r, 0, 'CO', hf)
            ws.write(r, 1, 'Level', hf)
            for c, po in enumerate(po_cols_ordered):
                ws.write(r, c + 2, po, hf)
            r += 1
            
            # Build a mapping of CO to its level for easy lookup
            co_level_map = {str(co).upper().replace(" ", ""): lvl for co, lvl in co_levels.items()}
            
            # Data rows: one per CO showing weight(contribution) for each PO
            weight_fmt = wb.add_format({'border': 1, 'align': 'center', 'font_size': 9})
            for co in sorted_cos:
                co_key = str(co).upper().replace(" ", "")
                level = co_level_map.get(co_key, 0)
                ws.write(r, 0, co, cf)
                ws.write(r, 1, level, lf.get(level, cf))
                
                for c, po in enumerate(po_cols_ordered):
                    # Find this CO's contribution to this PO
                    po_info = po_contributions.get(po, {})
                    contrib_list = po_info.get('contributions', [])
                    co_contrib = next((x for x in contrib_list if str(x['co']).upper().replace(" ", "") == co_key), None)
                    
                    if co_contrib:
                        # Show as "weight (contribution)"
                        cell_text = f"{int(co_contrib['weight'])} ({co_contrib['contribution']})"
                        ws.write(r, c + 2, cell_text, weight_fmt)
                    else:
                        ws.write(r, c + 2, '-', cf)
                r += 1
            
            # Summary rows
            sum_row_fmt = wb.add_format({'bold': True, 'bg_color': '#e0e7ff', 'border': 1, 'align': 'center'})
            
            # Σ Weights row
            ws.write(r, 0, 'Σ Weights', sum_row_fmt)
            ws.write(r, 1, '', sum_row_fmt)
            for c, po in enumerate(po_cols_ordered):
                ws.write(r, c + 2, po_contributions.get(po, {}).get('sum_weights', 0), sum_row_fmt)
            r += 1
            
            # Σ Contributions row
            ws.write(r, 0, 'Σ Contributions', sum_row_fmt)
            ws.write(r, 1, '', sum_row_fmt)
            for c, po in enumerate(po_cols_ordered):
                ws.write(r, c + 2, po_contributions.get(po, {}).get('sum_contributions', 0), sum_row_fmt)
            r += 1
            
            # Weighted Average row
            avg_fmt = wb.add_format({'bold': True, 'bg_color': '#c7d2fe', 'border': 1, 'align': 'center', 'num_format': '0.00'})
            ws.write(r, 0, 'Weighted Avg', avg_fmt)
            ws.write(r, 1, '', avg_fmt)
            for c, po in enumerate(po_cols_ordered):
                ws.write(r, c + 2, po_contributions.get(po, {}).get('weighted_avg', 0), avg_fmt)
            r += 1
            
            # Final Level row (with color coding)
            ws.write(r, 0, 'Final Level', sf)
            ws.write(r, 1, '', sf)
            for c, po in enumerate(po_cols_ordered):
                final_lvl = po_contributions.get(po, {}).get('final_level', 0)
                ws.write(r, c + 2, final_lvl, lf.get(final_lvl, cf))
            r += 2
            
            # Original PO/PSO summary row (kept for backward compatibility)
            ws.merge_range(r, 0, r, num_po_cols + 1, 'PO/PSO Attainment Summary (Weighted Averages)', sf)
            r += 1
            pf = pd.DataFrame(po_data)
            for c, h in enumerate(pf.columns): ws.write(r, c, h, hf)
            r += 1
            for _, row in pf.iterrows():
                for c, h in enumerate(pf.columns):
                    v = row[h]; f = lf[3] if v >= 2.5 else lf[2] if v >= 1.5 else lf[1] if v >= 0.5 else lf[0]
                    ws.write(r, c, v, f)
        
        if not df_co.empty:
            dfc = df_co.drop(columns=[c for c in df_co.columns if "PassInt" in c])
            dfc.to_excel(writer, sheet_name='Student_Details', index=False, startrow=1)
            writer.sheets['Student_Details'].merge_range(0, 0, 0, len(dfc.columns)-1, 'Student CO', tf)
        
        df_marks.to_excel(writer, sheet_name='Raw_Marks', index=False, startrow=1)
        writer.sheets['Raw_Marks'].merge_range(0, 0, 0, len(df_marks.columns)-1, 'Raw Marks', tf)
        
        if atkt:
            ws4 = wb.add_worksheet('ATKT')
            ws4.merge_range(0, 0, 0, 3, f'ATKT ({atkt_threshold})', tf)
            for c, h in enumerate(['Roll', 'Name', 'Total', 'Status']): ws4.write(1, c, h, hf)
            for i, s in enumerate(atkt): ws4.write(i+2, 0, s['Roll_No'], cf); ws4.write(i+2, 1, s['Name'], cf); ws4.write(i+2, 2, s['Total'], cf); ws4.write(i+2, 3, 'ATKT', cf)
        
        if medical_rolls:
            ws5 = wb.add_worksheet('Medical')
            ws5.merge_range(0, 0, 0, 2, 'Medical', tf)
            for c, h in enumerate(['Roll', 'Name', 'Status']): ws5.write(1, c, h, hf)
            for i, roll in enumerate(medical_rolls):
                rec = df_stu[df_stu['Roll_No'].astype(str) == roll] if df_stu is not None else pd.DataFrame()
                ws5.write(i+2, 0, roll, cf); ws5.write(i+2, 1, rec.iloc[0]['Student_Name'] if not rec.empty else "Unknown", cf); ws5.write(i+2, 2, 'MEDICAL', cf)
    
    output.seek(0)
    return send_file(output, download_name="NBA_Report.xlsx", as_attachment=True)


if __name__ == '__main__':
    app.run(debug=True)