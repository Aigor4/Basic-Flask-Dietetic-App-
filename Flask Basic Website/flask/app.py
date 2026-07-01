from flask import Flask, Blueprint, render_template, redirect, request, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timezone
from flask_login import UserMixin, LoginManager, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from flask_scss import Scss
import logging
from logging.handlers import RotatingFileHandler
import os
from sqlalchemy.exc import IntegrityError

app = Flask(__name__)
Scss(app, asset_dir='assets', static_dir='static/css')

app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///apka.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SECRET_KEY"] = "12345678"

db = SQLAlchemy(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = "auth.login"

os.makedirs("logs", exist_ok=True)

log_formatter = logging.Formatter(
    "[%(asctime)s] %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)

file_handler = RotatingFileHandler(
    "logs/app.log",
    maxBytes=1_000_000,
    backupCount=5,
    encoding="utf-8"
)
file_handler.setLevel(logging.INFO)
file_handler.setFormatter(log_formatter)

logger = logging.getLogger("apka")
logger.setLevel(logging.INFO)
logger.addHandler(file_handler)


class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password = db.Column(db.String(100), nullable=False)
    daily_kcal_goal = db.Column(db.Integer, default=2000)
    is_admin = db.Column(db.Boolean, default=False)
    logs = db.relationship("DailyLog", backref="user", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<User id={self.id}>"


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    kcal = db.Column(db.Float, nullable=False)
    protein = db.Column(db.Float, default=0.0)
    carbs = db.Column(db.Float, default=0.0)
    fat = db.Column(db.Float, default=0.0)
    is_active = db.Column(db.Boolean, default=True)

    def __repr__(self) -> str:
        return f"<Product id={self.id}>"


class DailyLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('product.id'), nullable=False)
    date = db.Column(db.Date, default=lambda: datetime.now(timezone.utc).date())
    amount_gr = db.Column(db.Float, nullable=False)
    product = db.relationship('Product')

    def __repr__(self) -> str:
        return f"<DailyLog id={self.id}>"


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


auth = Blueprint('auth', __name__)


@auth.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")
        daily_kcal_goal = request.form.get("daily_kcal_goal")
        admin_secret = request.form.get("admin_secret")

        is_admin = False
        if admin_secret:
            if admin_secret == "12345678":
                is_admin = True
            else:
                logger.warning("Nieudana próba rejestracji z błędnym hasłem admina (użytkownik: %s)", username)
                return "Błąd! Nieprawidłowe hasło administratora", 403

        hashed_pw = generate_password_hash(password, method='pbkdf2:sha256')

        try:
            new_user = User(
                username=username,
                password=hashed_pw,
                daily_kcal_goal=int(daily_kcal_goal) if daily_kcal_goal else 2000,
                is_admin=is_admin
            )
            db.session.add(new_user)
            db.session.commit()
            logger.info("Zarejestrowano nowego użytkownika: '%s' (admin=%s)", username, is_admin)
            return redirect(url_for('auth.login'))
        except Exception as e:
            db.session.rollback()
            logger.error("Błąd rejestracji użytkownika '%s': %s", username, e)
            return f"Błąd bazy: {e}", 500

    return render_template("register.html")


@auth.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username")
        password = request.form.get("password")

        user = User.query.filter_by(username=username).first()
        if user and check_password_hash(user.password, password):
            login_user(user)
            logger.info("Logowanie: użytkownik '%s' zalogował się pomyślnie", username)
            return redirect(url_for("user_panel"))
        else:
            logger.warning("Nieudana próba logowania dla użytkownika: '%s'", username)
            flash("Błędne dane!")
            return redirect(url_for("auth.login"))

    return render_template("login.html")


@auth.route("/logout", methods=["GET", "POST"])
@login_required
def logout():
    logger.info("Wylogowanie: użytkownik '%s' wylogował się", current_user.username)
    logout_user()
    flash("Wylogowano pomyślnie!")
    return redirect(url_for('home'))


app.register_blueprint(auth)


admin_panel = Blueprint('admin_panel', __name__)


@admin_panel.route("/admin_panel", methods=["GET", "POST"])
@login_required
def add_product():
    if request.method == "POST":
        name = request.form.get('name')
        kcal = request.form.get('kcal')
        protein = request.form.get('protein')
        carbs = request.form.get('carbs')
        fat = request.form.get('fat')

        try:
            new_product = Product(
                name=name,
                kcal=float(kcal),
                protein=float(protein) if protein else 0.0,
                carbs=float(carbs) if carbs else 0.0,
                fat=float(fat) if fat else 0.0
            )
            db.session.add(new_product)
            db.session.commit()
            logger.info("Admin '%s' dodał produkt: '%s' (%.1f kcal)", current_user.username, name, float(kcal))
            flash("Produkt dodany pomyślnie!", "success")
            return redirect("/admin_panel")
        except IntegrityError as e:
            db.session.rollback()
            error_msg = str(e.orig) if e.orig else str(e)
            if "nie jest produktem spozywczym" in error_msg or "blokuj_niejedzenie" in error_msg:
                flash("Nie można dodać tego produktu.", "error")
                logger.warning("Admin '%s' próbował dodać niedozwolony produkt: '%s'", current_user.username, name)
            else:
                flash(f"Błąd bazy danych: {error_msg}", "error")
                logger.error("Błąd dodawania produktu '%s' przez admina '%s': %s", name, current_user.username, e)
            return redirect("/admin_panel")
        except Exception as e:
            db.session.rollback()
            logger.error("Błąd dodawania produktu '%s': %s", name, e)
            return f"ERROR: {e}", 500

    products = Product.query.all()
    users = User.query.all()
    return render_template("admin_panel.html", products=products, users=users)


@admin_panel.route("/delete/<int:id>")
@login_required
def delete_product(id: int):
    product_to_delete = Product.query.get_or_404(id)
    try:
        logger.info("Admin '%s' usunął produkt: '%s' (id=%d)", current_user.username, product_to_delete.name, id)
        db.session.delete(product_to_delete)
        db.session.commit()
        flash("Produkt usunięty pomyślnie!", "success")
        return redirect("/admin_panel")
    except Exception as e:
        db.session.rollback()
        logger.error("Błąd usuwania produktu id=%d: %s", id, e)
        return f"ERROR: {e}", 500


@admin_panel.route("/update/<int:id>", methods=["GET", "POST"])
@login_required
def update(id: int):
    product = Product.query.get_or_404(id)
    if request.method == "POST":
        try:
            product.name = request.form.get("name")
            product.kcal = float(request.form.get('kcal'))
            product.protein = float(request.form.get('protein')) if request.form.get('protein') else 0.0
            product.carbs = float(request.form.get('carbs')) if request.form.get('carbs') else 0.0
            product.fat = float(request.form.get('fat')) if request.form.get('fat') else 0.0
            db.session.commit()
            logger.info("Admin '%s' zaktualizował produkt: '%s' (id=%d)", current_user.username, product.name, id)
            flash("Produkt zaktualizowany pomyślnie!", "success")
            return redirect(url_for('admin_panel.add_product'))
        except Exception as e:
            db.session.rollback()
            logger.error("Błąd aktualizacji produktu id=%d: %s", id, e)
            return f"ERROR: {e}", 500
    return render_template("edit.html", product=product)


@admin_panel.route("/delete_user/<int:id>")
@login_required
def delete_user(id: int):
    user_to_delete = db.get_or_404(User, id)
    try:
        logger.info("Admin '%s' usunął użytkownika: '%s' (id=%d)", current_user.username, user_to_delete.username, id)
        db.session.delete(user_to_delete)
        db.session.commit()
        flash("Użytkownik usunięty pomyślnie!", "success")
        return redirect(url_for("admin_panel.add_product"))
    except Exception as e:
        db.session.rollback()
        logger.error("Błąd usuwania użytkownika id=%d: %s", id, e)
        return f"ERROR: {e}", 500


@admin_panel.route("/edit_user/<int:id>", methods=["GET", "POST"])
@login_required
def edit_user(id: int):
    user_to_edit = db.get_or_404(User, id)

    if request.method == "POST":
        stara_nazwa = user_to_edit.username
        try:
            user_to_edit.username = request.form.get("username")
            user_to_edit.daily_kcal_goal = int(request.form.get("daily_kcal_goal"))
            user_to_edit.is_admin = "is_admin" in request.form
            db.session.commit()
            logger.info(
                "Admin '%s' edytował użytkownika: '%s' -> '%s' (id=%d)",
                current_user.username,
                stara_nazwa,
                user_to_edit.username,
                id
            )
            flash("Użytkownik zaktualizowany pomyślnie!", "success")
            return redirect(url_for("admin_panel.add_product"))
        except Exception as e:
            db.session.rollback()
            logger.error("Błąd edycji użytkownika id=%d: %s", id, e)
            return f"ERROR: {e}", 500

    return render_template("edit_user.html", user=user_to_edit)


app.register_blueprint(admin_panel)


@app.route("/user", methods=["GET", "POST"])
@login_required
def user_panel():
    if request.method == "POST":
        product_id = request.form.get("product_id")
        weight = request.form.get("amount_gr")

        if product_id and weight:
            try:
                new_entry = DailyLog(
                    user_id=current_user.id,
                    product_id=int(product_id),
                    amount_gr=float(weight)
                )
                db.session.add(new_entry)
                db.session.commit()
                logger.info("Użytkownik '%s' dodał wpis: produkt_id=%s, %.1f g", current_user.username, product_id, float(weight))
                flash("Wpis dodany pomyślnie!", "success")
            except IntegrityError:
                db.session.rollback()
                flash("Ilość gramów musi być większa od zera!", "error")
                logger.warning("Użytkownik '%s' próbował dodać nieprawidłową ilość: %s g (odrzucono)", current_user.username, weight)
            except Exception as e:
                db.session.rollback()
                logger.error("Błąd dodawania wpisu użytkownika '%s': %s", current_user.username, e)
                return f"ERROR: {e}", 500

        return redirect(url_for('user_panel'))

    goal = current_user.daily_kcal_goal or 2000
    user_logs = DailyLog.query.filter_by(user_id=current_user.id).all()
    total_consumed = sum([(log.amount_gr * log.product.kcal) / 100 for log in user_logs if log.product])
    left_to_eat = goal - total_consumed
    products = Product.query.filter_by(is_active=True).all()

    return render_template(
        "user.html",
        products=products,
        logs=user_logs,
        goal=goal,
        consumed=round(total_consumed, 1),
        left=round(left_to_eat, 1)
    )


@app.route("/date_panel", methods=["GET", "POST"])
@login_required
def date_panel():
    if request.method == "POST":
        date_str = request.form.get("date")
        chosen_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        product_id = request.form.get("product_id")
        amount = request.form.get("amount_gr")

        if product_id and amount:
            try:
                new_log = DailyLog(
                    date=chosen_date,
                    user_id=current_user.id,
                    product_id=int(product_id),
                    amount_gr=float(amount)
                )
                db.session.add(new_log)
                db.session.commit()
                logger.info(
                    "Użytkownik '%s' dodał wpis na datę %s: produkt_id=%s, %.1f g",
                    current_user.username,
                    chosen_date,
                    product_id,
                    float(amount)
                )
                flash("Wpis dodany pomyślnie!", "success")
            except Exception as e:
                db.session.rollback()
                logger.error("Błąd dodawania wpisu na datę dla użytkownika '%s': %s", current_user.username, e)
                return f"ERROR: {e}", 500

        return redirect(url_for('date_panel'))

    products = Product.query.filter_by(is_active=True).all()
    user_logs = DailyLog.query.filter_by(user_id=current_user.id).all()
    return render_template("date_panel.html", products=products, logs=user_logs)


@app.route("/")
def home():
    return render_template("home.html")


if __name__ == "__main__":
    import sass

    def skompiluj_style():
        try:
            os.makedirs("static/css", exist_ok=True)
            compiled_css = sass.compile(filename="assets/styles.scss", output_style="compressed")
            with open("static/css/styles.css", "w", encoding="utf-8") as f:
                f.write(compiled_css)
            print("SCSS skompilowany pomyślnie do static/css/styles.css")
        except Exception as e:
            print(f"BŁĄD KOMPILACJI SCSS: {e}")

    skompiluj_style()

    with app.app_context():
        db.create_all()

    logger.info("Aplikacja uruchomiona")
    app.run(debug=True, extra_files=["assets/styles.scss"])