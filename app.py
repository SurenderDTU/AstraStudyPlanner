import os
import csv
import io
import pdfkit
import json
import google.generativeai as genai
from datetime import datetime, timedelta
from flask import (
    Flask, render_template, redirect, url_for, flash, request,
    jsonify, Response, abort
)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (
    LoginManager, UserMixin, login_user, logout_user,
    current_user, login_required
)
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, ValidationError
from email_validator import validate_email, EmailNotValidError
from werkzeug.security import generate_password_hash, check_password_hash

# --- 1. APP CONFIGURATION ---
# Like telling our app its name and where its secret key is

# Find where this file is. This is our "base" folder.
BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
# A secret key is needed for forms and sessions (like a secret handshake)
app.config['SECRET_KEY'] = 'a-very-super-secret-key-you-should-change'
# Tell the app where its "memory box" (database) is
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + os.path.join(BASE_DIR, 'astra.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# After the app.config lines...

import os
# Configure the AI brain (it will look for the key later)
try:
    genai.configure(api_key=os.environ.get("GEMINI_API_KEY"))
except Exception as e:
    print("Error: Please make sure you set the GEMINI_API_KEY!")

# --- 2. INITIALIZE OUR "HELPERS" ---
# Connect the "memory box" (db) and "gatekeeper" (login) to our app
db = SQLAlchemy(app)
login_manager = LoginManager(app)
# If a non-logged-in user tries to see a "locked" page,
# send them to the 'login' page.
login_manager.login_view = 'login'
# The message to show them
login_manager.login_message = 'You need to login to see this page!'
login_manager.login_message_category = 'info' # Make it a nice blue box

# --- 3. DATABASE MODELS (Our "Data Blueprints") ---
# These classes are like blueprints for our "memory box"

# The 'user_loader' is the "gatekeeper's" main job.
# It finds a specific user by their ID.
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- USER Blueprint ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    # The "link" to all the plans this user creates
    plans = db.relationship('StudyPlan', backref='owner', lazy=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

# --- STUDY PLAN Blueprint ---
class StudyPlan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    plan_name = db.Column(db.String(100), nullable=False, default='My Study Plan')
    total_hours_per_week = db.Column(db.Float, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # The "link" back to the user who owns this plan
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    # The "link" to all the subjects in this plan
    subjects = db.relationship('Subject', backref='plan', lazy=True, cascade="all, delete-orphan")

# --- SUBJECT Blueprint ---
class Subject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    exam_date = db.Column(db.DateTime, nullable=False)
    difficulty = db.Column(db.Integer, nullable=False) # 1-5
    allocated_hours = db.Column(db.Float, default=0.0)
    hours_studied = db.Column(db.Float, default=0.0)
    # The "link" back to the plan this subject belongs to
    plan_id = db.Column(db.Integer, db.ForeignKey('study_plan.id'), nullable=False)


# --- 4. FORMS (Our "Form Builder" Blueprints) ---
# These classes use Flask-WTF to make secure forms

class RegistrationForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired()])
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    confirm_password = PasswordField('Confirm Password',
                                     validators=[DataRequired(), EqualTo('password', message='Passwords must match.')])
    submit = SubmitField('Sign Up')

    # Custom checkers
    def validate_username(self, username):
        user = User.query.filter_by(username=username.data).first()
        if user:
            raise ValidationError('That username is already taken. Please choose another.')

    def validate_email(self, email):
        try:
            # Use the email-validator library
            validate_email(email.data)
            user = User.query.filter_by(email=email.data).first()
            if user:
                raise ValidationError('That email is already in use. Please choose another.')
        except EmailNotValidError as e:
            raise ValidationError(str(e))

class LoginForm(FlaskForm):
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Login')


# --- 5. ROUTES (Our "Website Pages") ---
# These are the "addresses" for our website, like "/home" or "/login"

# --- Home / Welcome Page ---
@app.route('/')
def home():
    # If the user is already logged in, send them to their dashboard
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    return render_template('home.html')

# --- Registration Page ---
@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    form = RegistrationForm()
    if form.validate_on_submit():
        # Form is valid, create the new user
        new_user = User(username=form.username.data, email=form.email.data)
        new_user.set_password(form.password.data)
        db.session.add(new_user)
        db.session.commit()
        flash('Your account has been created! You can now log in.', 'success')
        return redirect(url_for('login'))
    return render_template('register.html', title='Register', form=form)

# --- Login Page ---
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and user.check_password(form.password.data):
            # Passwords match! Log the user in.
            login_user(user)
            flash('Login successful!', 'success')
            # Check if the user was trying to go somewhere before logging in
            next_page = request.args.get('next')
            return redirect(next_page) if next_page else redirect(url_for('dashboard'))
        else:
            flash('Login unsuccessful. Please check email and password.', 'danger')
    return render_template('login.html', title='Login', form=form)

# --- Logout Button ---
@app.route('/logout')
@login_required # This is a "locked" page
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('home'))

# --- Dashboard Page (Shows all plans) ---
@app.route('/dashboard')
@login_required # This is a "locked" page
def dashboard():
    # Find all plans owned by the *current* user
    plans = StudyPlan.query.filter_by(user_id=current_user.id).order_by(StudyPlan.created_at.desc()).all()
    return render_template('dashboard.html', title='Dashboard', plans=plans)

# --- Create New Plan Page ---
@app.route('/create-plan', methods=['GET', 'POST'])
@login_required
def create_plan():
    if request.method == 'POST':
        # --- THIS IS OUR "SMART ALGORITHM" ---
        try:
            # 1. Get the simple data
            plan_name = request.form.get('plan_name')
            total_hours_per_week = float(request.form.get('total_hours_per_week'))

            # 2. Get the "list" data for subjects
            subject_names = request.form.getlist('subject_name[]')
            exam_dates = request.form.getlist('exam_date[]')
            difficulties = request.form.getlist('difficulty[]')
            
            if not subject_names:
                flash('You must add at least one subject!', 'danger')
                return redirect(url_for('create_plan'))

            subjects_data = []
            total_weight = 0
            today = datetime.utcnow()

            # 3. First Loop: Calculate "weight" for each subject
            for i in range(len(subject_names)):
                name = subject_names[i]
                date_str = exam_dates[i]
                difficulty = int(difficulties[i])
                
                # Convert 'YYYY-MM-DD' string to a date object
                exam_date = datetime.strptime(date_str, '%Y-%m-%d')
                
                # Calculate days until exam
                days_until = (exam_date - today).days + 1 # +1 to avoid 0
                if days_until <= 0:
                    days_until = 1 # Exam is today or past, give it max priority
                
                # --- The "Smart" Part ---
                # Weight = (Difficulty) * (How "soon" the exam is)
                # "Soon-ness" (proximity) = 1 / days_until.
                # A closer exam (e.g., 1 day) has a high weight (1/1 = 1).
                # A far exam (e.g., 30 days) has a low weight (1/30 = 0.03).
                proximity_weight = 1 / days_until
                difficulty_weight = difficulty
                
                # We multiply by 1000 just to get bigger, nicer numbers
                total_subject_weight = (difficulty_weight * 5) + (proximity_weight * 100)
                
                total_weight += total_subject_weight
                
                subjects_data.append({
                    'name': name,
                    'exam_date': exam_date,
                    'difficulty': difficulty,
                    'weight': total_subject_weight
                })

            # 4. Create the main "Plan" object
            new_plan = StudyPlan(
                plan_name=plan_name,
                total_hours_per_week=total_hours_per_week,
                owner=current_user
            )
            db.session.add(new_plan)
            # We must "commit" here to get the new_plan.id
            db.session.commit()

            # 5. Second Loop: Calculate hours and create "Subject" objects
            for data in subjects_data:
                # How much of the "total pie" does this subject get?
                percentage_of_hours = data['weight'] / total_weight
                # Calculate the hours for this subject
                allocated_hours = percentage_of_hours * total_hours_per_week
                
                new_subject = Subject(
                    name=data['name'],
                    exam_date=data['exam_date'],
                    difficulty=data['difficulty'],
                    allocated_hours=round(allocated_hours, 2),
                    plan_id=new_plan.id # Link it to the plan we just made
                )
                db.session.add(new_subject)

            # 6. Save all the new subjects to the database
            db.session.commit()
            
            flash('Your new study plan has been created!', 'success')
            return redirect(url_for('view_plan', plan_id=new_plan.id))

        except Exception as e:
            # If anything went wrong, "undo" the changes
            db.session.rollback()
            flash(f'An error occurred: {e}. Please try again.', 'danger')

    # This is for the 'GET' request (just showing the page)
    return render_template('new_plan.html', title='Create New Plan')

# --- View a Single Plan Page (with Chart!) ---
@app.route('/plan/<int:plan_id>')
@login_required
def view_plan(plan_id):
    plan = StudyPlan.query.get_or_404(plan_id)
    # Security check: Make sure the user viewing the plan is the one who "owns" it
    if plan.owner != current_user:
        abort(403) # "Forbidden" error
    
    # Prepare data for the chart
    chart_labels = []
    chart_data = []
    for subject in plan.subjects:
        chart_labels.append(subject.name)
        chart_data.append(subject.allocated_hours)

    chart_data_json = json.dumps({
        'labels': chart_labels,
        'data': chart_data,
        'plan_name': plan.plan_name
    })

    return render_template(
        'view_plan.html',
        title=plan.plan_name,
        plan=plan,
        chart_data=chart_data_json
    )

# --- Delete a Plan ---
@app.route('/plan/<int:plan_id>/delete', methods=['POST'])
@login_required
def delete_plan(plan_id):
    plan = StudyPlan.query.get_or_404(plan_id)
    if plan.owner != current_user:
        abort(403)
    
    db.session.delete(plan)
    db.session.commit()
    flash('Plan has been deleted.', 'success')
    return redirect(url_for('dashboard'))

# --- Progress Tracker Page ---
@app.route('/progress', methods=['GET', 'POST'])
@login_required
def progress():
    # Find the user's *most recent* study plan
    my_plan = StudyPlan.query.filter_by(user_id=current_user.id).order_by(StudyPlan.created_at.desc()).first()

    if not my_plan:
        flash('You need to create a study plan first!', 'warning')
        return redirect(url_for('create_plan'))

    if request.method == 'POST':
        # User is submitting new "hours studied"
        try:
            for subject in my_plan.subjects:
                # Find the form data for *this* subject
                # e.g., "hours_studied_5"
                form_field_name = f'hours_studied_{subject.id}'
                studied_input = request.form.get(form_field_name)
                
                if studied_input:
                    subject.hours_studied = float(studied_input)
            
            db.session.commit()
            flash('Progress updated!', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Error updating progress: {e}', 'danger')
        
        # Redirect back to the same page to show the updates
        return redirect(url_for('progress'))

    # 'GET' request: Just show the page
    # Prepare data for the progress bar chart
    chart_labels = []
    allocated_data = []
    studied_data = []
    for subject in my_plan.subjects:
        chart_labels.append(subject.name)
        allocated_data.append(subject.allocated_hours)
        studied_data.append(subject.hours_studied)

    chart_data_json = json.dumps({
        'labels': chart_labels,
        'allocated': allocated_data,
        'studied': studied_data
    })

    return render_template(
        'progress.html',
        title='Progress Tracker',
        plan=my_plan,
        chart_data=chart_data_json
    )

# --- AI Study-Bot Page ---
@app.route('/ai-assistant')
@login_required
def ai_assistant():
    return render_template('ai_assistant.html', title='AI StudyBot')

# --- "Mock" AI Bot Logic ---
# This is the "brain" for the bot. It's the Gemini realtime AI.
@app.route('/ask-bot', methods=['POST'])
@login_required
def ask_bot():
    query = request.json.get('query', '').lower().strip()

    if not query:
        return jsonify({'response': 'Please ask a question.'})

    try:
        # We tell the brain its name and job!
        system_prompt = (
            "You are ASTRA, a friendly and encouraging study assistant. "
            "Keep your answers helpful, concise, and focused on study techniques."
        )

        # This is the line that calls the giant brain (Gemini)
        model = genai.GenerativeModel(
            model_name='gemini-2.5-flash',
            system_instruction=system_prompt
        )

        response = model.generate_content(query)

        # Send the real answer back to the user
        return jsonify({'response': response.text})

    except Exception as e:
        # If the phone number is wrong, it tells the user.
        print(f"Error with Generative AI: {e}")
        return jsonify({'response': 'Sorry, I lost the connection to my brain. Please check the secret key.'})

# --- Profile Page ---
@app.route('/profile')
@login_required
def profile():
    plan_count = StudyPlan.query.filter_by(user_id=current_user.id).count()
    return render_template(
        'profile.html',
        title='My Profile',
        user=current_user,
        plan_count=plan_count
    )
    
# --- EXPORTING ROUTES ---

# --- Export to CSV ---
@app.route('/plan/<int:plan_id>/export/csv')
@login_required
def export_csv(plan_id):
    plan = StudyPlan.query.get_or_404(plan_id)
    if plan.owner != current_user:
        abort(403)
        
    # We'll "build" the CSV file in memory
    output = io.StringIO()
    writer = csv.writer(output)
    
    # Write the Header
    writer.writerow(['Subject', 'Exam Date', 'Difficulty (1-5)', 'Allocated Hours per Week'])
    
    # Write the Data
    for subject in plan.subjects:
        writer.writerow([
            subject.name,
            subject.exam_date.strftime('%Y-%m-%d'),
            subject.difficulty,
            subject.allocated_hours
        ])
        
    output.seek(0) # Go back to the "start" of the file
    
    return Response(
        output,
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment;filename=study_plan_{plan.id}.csv"}
    )

# --- Export to PDF ---
@app.route('/plan/<int:plan_id>/export/pdf')
@login_required
def export_pdf(plan_id):
   # ... (inside the export_pdf function) ...
    
    # We "render" the template, but instead of showing it,
    # we save it as a string variable.
    rendered_html = render_template('plan_pdf.html', plan=plan)
    
    # --- ADD THIS PART ---
    # This is the "address" you found.
    # The 'r' tells Python to treat backslashes as normal characters.
    path_to_wkhtmltopdf = r'C:\Program Files\wkhtmltopdf\bin\wkhtmltopdf.exe'
    config = pdfkit.configuration(wkhtmltopdf=path_to_wkhtmltopdf)
    # --- END OF ADDED PART ---

    try:
        # Generate the PDF from our HTML string
        # We added 'configuration=config' to the end
        pdf = pdfkit.from_string(rendered_html, False, configuration=config)
        
        return Response(
            pdf,

            mimetype="application/pdf",
            headers={"Content-Disposition": f"attachment;filename=study_plan_{plan.id}.pdf"}
        )
    except IOError as e:
        # This *usually* means 'wkhtmltopdf' is not installed or can't be found
        flash(f'PDF Error: Could not run wkhtmltopdf. Is it installed and in your PATH? Error: {e}', 'danger')
        return redirect(url_for('view_plan', plan_id=plan.id))


# --- 6. RUN THE APP ---
# This is the "on" switch for our app

if __name__ == '__main__':
    # This little "with" block is important.
    # It makes sure our app knows where it is *before*
    # it tries to build the database.
    with app.app_context():
        # This command creates the 'astra.db' file
        # and all the tables (User, StudyPlan, Subject)
        # if they don't already exist.
        db.create_all()
    
    # Start the website!
    app.run(debug=True)