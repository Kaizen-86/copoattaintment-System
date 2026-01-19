import sqlite3, json

def get_atkt_students_sim():
    try:
        conn = sqlite3.connect('attainment.db')
        conn.row_factory = sqlite3.Row
        
        print("Fetching confirmed subjects...")
        confirmed_subjects = conn.execute("SELECT DISTINCT subject, class_name FROM moderation WHERE is_confirmed = 1").fetchall()
        confirmed_list = [(r['subject'], r['class_name']) for r in confirmed_subjects]
        print(f"Confirmed: {confirmed_list}")
        
        print("Fetching history...")
        rows = conn.execute("SELECT * FROM student_marks_history WHERE exam_type IN ('marks', 'moderated', 'internal') ORDER BY subject, roll_no").fetchall()
        conn.close()
        
        print(f"Total history rows: {len(rows)}")
        confirmed_rows = [r for r in rows if (r['subject'], r['class_name']) in confirmed_list]
        print(f"Confirmed rows: {len(confirmed_rows)}")
        
        atkt_students = []
        threshold = 40.0
        
        for row in confirmed_rows:
            total = row['total_marks'] or 0
            max_marks = row['max_marks'] or 100
            
            passing = threshold
            print(f"Processing {row['student_name']} (Roll: {row['roll_no']}): Total={total}, Passing={passing}")
            
            if total < passing:
                shortfall = passing - total
                atkt_students.append({
                    'roll_no': row['roll_no'],
                    'student_name': row['student_name'],
                    'subject': row['subject'],
                    'class_name': row['class_name'],
                    'total_marks': total,
                    'passing_threshold': passing,
                    'shortfall': round(shortfall, 1),
                    'can_pass_with_grace': shortfall <= 10
                })
        
        return atkt_students
    except Exception as e:
        return {"error": str(e)}

print(json.dumps(get_atkt_students_sim(), indent=2))
