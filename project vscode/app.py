from flask import Flask, render_template, request, redirect, session, flash, send_from_directory
import oracledb
import os
from werkzeug.utils import secure_filename
from datetime import datetime

app = Flask(__name__)
app.secret_key = "supersecretkey"
UPLOAD_FOLDER = "static/uploads"
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

# Allowed file extensions
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# Ensure upload directory exists
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

# Oracle DB connection
def get_db():
    return oracledb.connect(user="cit", password="cit", dsn="localhost:1521/XEPDB1")

# Calculate priority based on number of reports from same location (district + city)
def calculate_priority(district, city):
    conn = get_db()
    cur = conn.cursor()
    
    # Check for complaints from the same location (district + city) in last 7 days
    cur.execute("""
        SELECT COUNT(*) as location_count 
        FROM complaints 
        WHERE district = :1 
        AND city = :2
        AND created_at >= SYSDATE - 7
        AND status != 'Resolved'
    """, (district, city))
    
    location_count = cur.fetchone()[0]
    
    # Calculate priority based on exact rules
    priority_score = 3  # Default: Low priority
    
    # Rule 1: 3 or more reports from same location = High priority
    if location_count >= 3:
        priority_score = 1  # High priority
        print(f"High priority: {location_count} complaints from {district}, {city}")
    
    # Rule 2: 2 reports from same location = Medium priority
    elif location_count == 2:
        priority_score = 2  # Medium priority
        print(f"Medium priority: {location_count} complaints from {district}, {city}")
    
    # Rule 3: All other reports = Low priority (default)
    else:
        priority_score = 3  # Low priority
        print(f"Low priority: {location_count} complaints from {district}, {city}")
    
    cur.close()
    conn.close()
    
    return priority_score

# Home route - Redirects to citizen dashboard
@app.route("/")
def home():
    if "user_id" in session:
        if session["role"] == "citizen":
            return redirect("/citizen_dashboard")
        else:
            return redirect("/dashboard")
    return redirect("/login")

# Citizen Dashboard - New page with two options
@app.route("/citizen_dashboard")
def citizen_dashboard():
    if "role" not in session or session["role"] != "citizen":
        return redirect("/login")
    return render_template("citizen_dashboard.html")

# Citizen Complaint Status - New page to view their complaints
@app.route("/my_complaints")
def my_complaints():
    if "role" not in session or session["role"] != "citizen":
        return redirect("/login")
    
    conn = get_db()
    cur = conn.cursor()
    
    # Get all complaints by this citizen
    cur.execute("""
        SELECT id, title, description, status, photo, created_at, priority, 
               district, city, state, category, landmark, google_map_link
        FROM complaints 
        WHERE user_id = :1 
        ORDER BY created_at DESC
    """, (session["user_id"],))
    
    complaints = cur.fetchall()
    
    # Get statistics for the citizen
    cur.execute("""
        SELECT 
            COUNT(*) as total,
            COUNT(CASE WHEN status = 'Pending' THEN 1 END) as pending,
            COUNT(CASE WHEN status = 'In Progress' THEN 1 END) as in_progress,
            COUNT(CASE WHEN status = 'Resolved' THEN 1 END) as resolved
        FROM complaints 
        WHERE user_id = :1
    """, (session["user_id"],))
    
    stats = cur.fetchone()
    
    cur.close()
    conn.close()
    
    return render_template("my_complaints.html", complaints=complaints, stats=stats)

# Citizen Register
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"]
        email = request.form["email"]
        password = request.form["password"]
        
        conn = get_db()
        cur = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO users (name, email, password, role) VALUES (:1, :2, :3, 'citizen')",
                (name, email, password)
            )
            conn.commit()
            flash("Registration successful. Please login.", "success")
            return redirect("/login")
        except Exception as e:
            flash("Email already exists!", "danger")
        finally:
            cur.close()
            conn.close()
    return render_template("register.html")

# Login
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"]
        password = request.form["password"]
        
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT id, name, password, role FROM users WHERE email=:1", (email,))
        user = cur.fetchone()
        cur.close()
        conn.close()

        if user and user[2] == password:
            session["user_id"] = user[0]
            session["name"] = user[1]
            session["role"] = user[3]
            flash(f"Welcome back, {user[1]}!", "success")
            if user[3] == "citizen":
                return redirect("/citizen_dashboard")
            else:
                return redirect("/dashboard")
        else:
            flash("Invalid email or password", "danger")
    return render_template("login.html")

# Logout
@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out successfully.", "info")
    return redirect("/login")

# Citizen Complaint Form
@app.route("/complaint", methods=["GET", "POST"])
def complaint():
    if "role" not in session or session["role"] != "citizen":
        return redirect("/login")

    if request.method == "POST":
        title = request.form["title"]
        description = request.form["description"]
        latitude = request.form.get("latitude", "")
        longitude = request.form.get("longitude", "")
        address = request.form.get("address", "")
        district = request.form.get("district", "Unknown")
        city = request.form.get("city", "Unknown")
        state = request.form.get("state", "Unknown")
        category = request.form.get("category", "Other")
        landmark = request.form.get("landmark", "")
        google_map_link = request.form.get("google_map_link", "")
        urgency = request.form.get("urgency", "medium")

        # Calculate priority based on location (district + city)
        priority = calculate_priority(district, city)

        photo = None
        if 'image' in request.files:
            image = request.files['image']
            if image and image.filename != '' and allowed_file(image.filename):
                filename = secure_filename(image.filename)
                filename = f"{session['user_id']}_{int(datetime.now().timestamp())}_{filename}"
                photo_path = os.path.join(app.config["UPLOAD_FOLDER"], filename)
                image.save(photo_path)
                photo = f"uploads/{filename}"

        conn = get_db()
        cur = conn.cursor()
        
        # Insert complaint with all fields
        cur.execute("""INSERT INTO complaints (user_id, title, description, photo, latitude, longitude, 
                       location, status, priority, district, city, state, category, landmark, google_map_link)
                       VALUES (:1, :2, :3, :4, :5, :6, :7, 'Pending', :8, :9, :10, :11, :12, :13, :14)""",
                    (session["user_id"], title, description, photo, latitude, longitude, address, 
                     priority, district, city, state, category, landmark, google_map_link))
        
        conn.commit()
        cur.close()
        conn.close()

        flash("Complaint submitted successfully!", "success")
        return redirect("/my_complaints")

    return render_template("complaint.html")

# Serve uploaded files
@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

# Admin Dashboard with Priority Sorting
@app.route("/dashboard")
def dashboard():
    if "role" not in session or session["role"] != "admin":
        return redirect("/login")

    sort_by = request.args.get('sort', 'priority')  # Default sort by priority
    conn = get_db()
    cur = conn.cursor()
    
    # Get complaints with location counts for priority explanation
    if sort_by == 'priority':
        cur.execute("""
            SELECT c.id, u.name, c.title, c.description, c.status, c.photo, 
                   c.latitude, c.longitude, c.location, c.created_at, c.priority,
                   c.district, c.city, c.state, c.category, c.landmark, c.google_map_link,
                   (SELECT COUNT(*) FROM complaints c2 
                    WHERE c2.district = c.district 
                    AND c2.city = c.city
                    AND c2.created_at >= SYSDATE - 7
                    AND c2.status != 'Resolved') as location_count
            FROM complaints c 
            JOIN users u ON c.user_id=u.id
            ORDER BY c.priority ASC, c.created_at DESC
        """)
    elif sort_by == 'district':
        cur.execute("""
            SELECT c.id, u.name, c.title, c.description, c.status, c.photo, 
                   c.latitude, c.longitude, c.location, c.created_at, c.priority,
                   c.district, c.city, c.state, c.category, c.landmark, c.google_map_link,
                   (SELECT COUNT(*) FROM complaints c2 
                    WHERE c2.district = c.district 
                    AND c2.city = c.city
                    AND c2.created_at >= SYSDATE - 7
                    AND c2.status != 'Resolved') as location_count
            FROM complaints c 
            JOIN users u ON c.user_id=u.id
            ORDER BY c.district, c.city, c.priority ASC, c.created_at DESC
        """)
    elif sort_by == 'recent':
        cur.execute("""
            SELECT c.id, u.name, c.title, c.description, c.status, c.photo, 
                   c.latitude, c.longitude, c.location, c.created_at, c.priority,
                   c.district, c.city, c.state, c.category, c.landmark, c.google_map_link,
                   (SELECT COUNT(*) FROM complaints c2 
                    WHERE c2.district = c.district 
                    AND c2.city = c.city
                    AND c2.created_at >= SYSDATE - 7
                    AND c2.status != 'Resolved') as location_count
            FROM complaints c 
            JOIN users u ON c.user_id=u.id
            ORDER BY c.created_at DESC
        """)
    else:
        cur.execute("""
            SELECT c.id, u.name, c.title, c.description, c.status, c.photo, 
                   c.latitude, c.longitude, c.location, c.created_at, c.priority,
                   c.district, c.city, c.state, c.category, c.landmark, c.google_map_link,
                   (SELECT COUNT(*) FROM complaints c2 
                    WHERE c2.district = c.district 
                    AND c2.city = c.city
                    AND c2.created_at >= SYSDATE - 7
                    AND c2.status != 'Resolved') as location_count
            FROM complaints c 
            JOIN users u ON c.user_id=u.id
            ORDER BY c.priority ASC, c.created_at DESC
        """)
    
    complaints = cur.fetchall()
    
    # Get statistics for dashboard
    cur.execute("""
        SELECT 
            COUNT(*) as total,
            COUNT(CASE WHEN priority = 1 THEN 1 END) as high_priority,
            COUNT(CASE WHEN priority = 2 THEN 1 END) as medium_priority,
            COUNT(CASE WHEN priority = 3 THEN 1 END) as low_priority,
            COUNT(CASE WHEN status = 'Pending' THEN 1 END) as pending,
            COUNT(CASE WHEN status = 'In Progress' THEN 1 END) as in_progress,
            COUNT(CASE WHEN status = 'Resolved' THEN 1 END) as resolved
        FROM complaints
    """)
    stats = cur.fetchone()
    
    # Get location statistics (district + city)
    cur.execute("""
        SELECT 
            district,
            city,
            COUNT(*) as total_complaints,
            COUNT(CASE WHEN created_at >= SYSDATE - 7 THEN 1 END) as recent_complaints,
            COUNT(CASE WHEN priority = 1 THEN 1 END) as high_priority_count
        FROM complaints 
        WHERE district IS NOT NULL AND city IS NOT NULL
        GROUP BY district, city
        ORDER BY recent_complaints DESC, total_complaints DESC
    """)
    location_stats = cur.fetchall()
    
    cur.close()
    conn.close()

    return render_template("dashboard.html", complaints=complaints, stats=stats, 
                         location_stats=location_stats, sort_by=sort_by)

# Update complaint status
@app.route("/update_status/<int:complaint_id>", methods=["POST"])
def update_status(complaint_id):
    if "role" not in session or session["role"] != "admin":
        return redirect("/login")
    
    new_status = request.form["status"]
    
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE complaints SET status = :1 WHERE id = :2", (new_status, complaint_id))
    conn.commit()
    cur.close()
    conn.close()
    
    flash("Status updated successfully!", "success")
    return redirect("/dashboard")

if __name__ == "__main__":
    app.run(debug=True)