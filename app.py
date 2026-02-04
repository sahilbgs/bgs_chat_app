import os
import json
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, abort
from datetime import datetime, timezone, timedelta
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func
from werkzeug.security import generate_password_hash, check_password_hash
from pywebpush import webpush, WebPushException
from flask_login import UserMixin
from functools import wraps

app = Flask(__name__)
app.secret_key = 'devsecret'

# SQLAlchemy config
app.config['SQLALCHEMY_DATABASE_URI'] = (
    "mysql+pymysql://bgschatapp:root%40sahil@bgschatapp.mysql.pythonanywhere-services.com/bgschatapp$default?charset=utf8mb4"
)
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_POOL_RECYCLE'] = 280

# Remember Me Config
app.config['REMEMBER_COOKIE_DURATION'] = timedelta(days=30)
app.config['REMEMBER_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_SECURE'] = False

# VAPID keys for web push
VAPID_PRIVATE_KEY = "gWc83SMfy44drq5w_HF7KpIrv11Oi02Kw46RzQEMty0"
VAPID_PUBLIC_KEY = "BOSkdeqkT7m68xexdhV8I4yAvvZm1dl-swbDn5zaV93gqPS79EX-YLzgIvIsOvQFm7f9UMcabbpupSSGkRzmp0s"
VAPID_CLAIMS = {
    "sub": "mailto:hackersahil038@gmail.com"
}

# Initialize extensions
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# --- Database Fix Block ---
from sqlalchemy import event, exc
from sqlalchemy.engine import Engine

@event.listens_for(Engine, "connect")
def connect(dbapi_connection, connection_record):
    connection_record.info['pid'] = os.getpid()

@event.listens_for(Engine, "checkout")
def checkout(dbapi_connection, connection_record, connection_proxy):
    pid = os.getpid()
    if connection_record.info['pid'] != pid:
        connection_record.connection = connection_proxy.connection = None
        raise exc.DisconnectionError(
            "Connection record belongs to pid %s, "
            "attempting to check out in pid %s" %
            (connection_record.info['pid'], pid)
        )

@event.listens_for(Engine, "engine_connect")
def ping_connection(connection, branch):
    if branch:
        return
    save_should_close_with_result = connection.should_close_with_result
    connection.should_close_with_result = False
    try:
        connection.scalar(db.select(1))
        connection.commit()
    except exc.DBAPIError as err:
        if err.connection_invalidated:
            connection.scalar(db.select(1))
            connection.commit()
        else:
            connection.rollback()
            raise
    finally:
        connection.should_close_with_result = save_should_close_with_result
# --- END OF DATABASE FIX BLOCK ---

@app.template_filter('datetime')
def format_datetime(value, format='%I:%M %p'):
    if value == 'now':
        return datetime.now().strftime(format)
    if isinstance(value, datetime):
        return value.strftime(format)
    return value

# --- Models (Defined only ONCE) ---
followers = db.Table('follow',
    db.Column('follower_id', db.Integer, db.ForeignKey('user.id')),
    db.Column('following_id', db.Integer, db.ForeignKey('user.id'))
)

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    avatar_url = db.Column(db.String(255))
    bio = db.Column(db.String(255))
    last_active = db.Column(db.DateTime)
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    last_login_ip = db.Column(db.String(45))
    posts = db.relationship('Post', backref='author', lazy=True)
    subscriptions = db.relationship('PushSubscription', backref='user', lazy=True, cascade="all, delete-orphan")
    following = db.relationship(
        'User', secondary=followers,
        primaryjoin=(followers.c.follower_id == id),
        secondaryjoin=(followers.c.following_id == id),
        backref=db.backref('followers', lazy='dynamic'), lazy='dynamic'
    )

class Post(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    content = db.Column(db.Text)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    likes = db.relationship('Like', backref='post', lazy=True, cascade="all, delete-orphan")
    comments = db.relationship('Comment', backref='post', lazy=True, cascade="all, delete-orphan")

class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    from_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    to_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    seen_at = db.Column(db.DateTime)
    is_deleted = db.Column(db.Boolean, server_default=db.text('0'), default=False, nullable=False)

class PushSubscription(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    subscription_json = db.Column(db.Text, nullable=False)

class Like(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('post.id'), nullable=False)

class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey('post.id'), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    author = db.relationship('User', backref='comments')

class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    type = db.Column(db.String(50), nullable=False)
    related_id = db.Column(db.Integer)
    content_preview = db.Column(db.String(100))
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), server_default=func.now())
    user = db.relationship('User', foreign_keys=[user_id])
    actor = db.relationship('User', foreign_keys=[actor_id])
# --- End Models ---


# --- ADMIN DECORATOR ---
def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            flash("You do not have permission to access this page.", "error")
            return redirect(url_for('home'))
        return f(*args, **kwargs)
    return decorated_function
# --- END ADMIN DECORATOR ---


# --- FUNCTION TO PROMOTE ADMIN USER ---
def setup_admin():
    """Checks for an ADMIN_EMAIL env var and promotes that user to admin."""
    ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL')
    if not ADMIN_EMAIL:
        print("INFO: ADMIN_EMAIL environment variable not set. Skipping admin promotion.")
        return

    user = User.query.filter_by(email=ADMIN_EMAIL).first()
    if user:
        if not user.is_admin:
            user.is_admin = True
            db.session.commit()
            print(f"SUCCESS: User '{user.username}' ({user.email}) has been promoted to admin.")
        else:
            print(f"INFO: User '{user.username}' ({user.email}) is already an admin.")
    else:
        print(f"WARNING: Admin email '{ADMIN_EMAIL}' is set, but no user was found with that email. Please register the user first.")
# --- END NEW FUNCTION ---


def send_web_push(subscription_info, message_body):
    """Helper function to send a web push notification."""
    try:
        webpush(
            subscription_info=json.loads(subscription_info),
            data=json.dumps(message_body),
            vapid_private_key=VAPID_PRIVATE_KEY,
            vapid_claims=VAPID_CLAIMS
        )
    except WebPushException as ex:
        print(f"Web Push Error: {ex}")
        if ex.response and ex.response.status_code in [404, 410]:
            expired_sub = PushSubscription.query.filter_by(subscription_json=json.dumps(ex.subscription_info)).first()
            if expired_sub:
                db.session.delete(expired_sub)
                db.session.commit()

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# CORRECTED @app.before_request with error handling
@app.before_request
def _touch_presence():
    if current_user.is_authenticated:
        try:
            current_user.last_active = datetime.now(timezone.utc)
            db.session.commit()
        except Exception as e:
            # If something goes wrong, roll back the session to keep the app stable
            print(f"Error in _touch_presence: {e}")
            db.session.rollback()

@app.route('/')
def home():
    if not current_user.is_authenticated:
        return redirect(url_for('login'))
    likes_subquery = db.session.query(Like.post_id, func.count(Like.id).label('like_count')).group_by(Like.post_id).subquery()
    comments_subquery = db.session.query(Comment.post_id, func.count(Comment.id).label('comment_count')).group_by(Comment.post_id).subquery()
    user_liked_subquery = db.session.query(Like.post_id.label('liked_post_id')).filter(Like.user_id == current_user.id).subquery()
    posts_with_stats = (
        db.session.query(
            Post,
            User,
            func.coalesce(likes_subquery.c.like_count, 0),
            func.coalesce(comments_subquery.c.comment_count, 0),
            (user_liked_subquery.c.liked_post_id != None)
        )
        .join(User, Post.user_id == User.id)
        .outerjoin(likes_subquery, Post.id == likes_subquery.c.post_id)
        .outerjoin(comments_subquery, Post.id == comments_subquery.c.post_id)
        .outerjoin(user_liked_subquery, Post.id == user_liked_subquery.c.liked_post_id)
        .order_by(Post.created_at.desc())
        .limit(100)
        .all()
    )
    return render_template('feed.html', posts_with_stats=posts_with_stats)


@app.route('/post', methods=['POST'])
@login_required
def create_post():
    content = request.form.get('content', '').strip()
    if content:
        p = Post(content=content, user_id=current_user.id)
        db.session.add(p)
        db.session.commit()
        notification_data = {
            "title": f"New Post from {current_user.username}",
            "body": content,
            "url": url_for('home', _external=True),
            "sound": True
        }
        for follower in current_user.followers:
            for sub in follower.subscriptions:
                send_web_push(sub.subscription_json, notification_data)
    else:
        flash('Post cannot be empty', 'error')
    return redirect(url_for('home'))

@app.route('/feed/poll')
@login_required
def feed_poll():
    last_post_id = request.args.get('since', 0, type=int)
    following_ids = [u.id for u in db.session.execute(current_user.following).scalars()]
    if not following_ids:
        return jsonify([])
    new_posts_query = (
        db.session.query(Post, User)
        .join(User, Post.user_id == User.id)
        .filter(Post.user_id.in_(following_ids), Post.id > last_post_id)
        .order_by(Post.created_at.desc())
    )
    new_posts = new_posts_query.all()
    if new_posts:
        latest_post, author = new_posts[0]
        return jsonify([{
            'id': latest_post.id,
            'content': latest_post.content,
            'author_username': author.username,
        }])
    return jsonify([])

@app.route('/post/<int:post_id>/delete', methods=['POST'])
@login_required
def delete_post(post_id: int):
    post = Post.query.get_or_404(post_id)
    if post.user_id != current_user.id:
        flash('You can only delete your own post', 'error')
        return redirect(request.referrer or url_for('home'))
    Comment.query.filter_by(post_id=post.id).delete()
    Like.query.filter_by(post_id=post.id).delete()
    Notification.query.filter_by(related_id=post.id, type='like').delete()
    Notification.query.filter_by(related_id=post.id, type='comment').delete()
    db.session.delete(post)
    db.session.commit()
    flash('Post deleted', 'info')
    return redirect(request.referrer or url_for('home'))

@app.route('/like/<int:post_id>', methods=['POST'])
@login_required
def like_post(post_id: int):
    post = Post.query.get_or_404(post_id)
    existing_like = Like.query.filter_by(user_id=current_user.id, post_id=post_id).first()
    is_liked = False
    if existing_like:
        db.session.delete(existing_like)
        Notification.query.filter_by(
            user_id=post.user_id,
            actor_id=current_user.id,
            type='like',
            related_id=post.id
        ).delete()
        is_liked = False
    else:
        db.session.add(Like(user_id=current_user.id, post_id=post_id))
        is_liked = True
        if post.user_id != current_user.id:
            notif = Notification(
                user_id=post.user_id,
                actor_id=current_user.id,
                type='like',
                related_id=post.id
            )
            db.session.add(notif)
            notification_data = {
                "title": f"{current_user.username} liked your post",
                "body": post.content[:50] + "...",
                "url": url_for('home', _external=True),
                "sound": True
            }
            for sub in post.author.subscriptions:
                send_web_push(sub.subscription_json, notification_data)
    db.session.commit()
    likes_count = Like.query.filter_by(post_id=post_id).count()
    return jsonify({
        'success': True,
        'likes_count': likes_count,
        'is_liked': is_liked
    })

@app.route('/post/<int:post_id>/comments', methods=['GET'])
@login_required
def get_comments(post_id: int):
    comments = Comment.query.filter_by(post_id=post_id).order_by(Comment.created_at.asc()).all()
    comments_data = [{
        'author': c.author.username,
        'content': c.content,
        'created_at': c.created_at.strftime('%b %d, %Y')
    } for c in comments]
    return jsonify(comments_data)


@app.route('/comment/<int:post_id>', methods=['POST'])
@login_required
def add_comment(post_id: int):
    content = request.form.get('content', '').strip()
    post = Post.query.get_or_404(post_id)
    if content:
        comment = Comment(user_id=current_user.id, post_id=post_id, content=content)
        db.session.add(comment)
        if post.user_id != current_user.id:
            notif = Notification(
                user_id=post.user_id,
                actor_id=current_user.id,
                type='comment',
                related_id=post.id,
                content_preview=content[:50]
            )
            db.session.add(notif)
            notification_data = {
                "title": f"{current_user.username} commented on your post",
                "body": content,
                "url": url_for('home', _external=True),
                "sound": True
            }
            for sub in post.author.subscriptions:
                send_web_push(sub.subscription_json, notification_data)
        db.session.commit()
    return redirect(request.referrer or url_for('home'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '')
        password = request.form.get('password', '')
        remember = True if request.form.get('remember') else False
        user = User.query.filter_by(email=email).first()
        if not user or not check_password_hash(user.password_hash, password):
            flash('Invalid credentials', 'error')
            return redirect(url_for('login'))
        login_user(user, remember=remember)
        try:
            user.last_login_ip = request.remote_addr
            db.session.commit()
        except Exception as e:
            print(f"Error updating IP: {e}")
            db.session.rollback()
        return redirect(url_for('home'))
    return render_template('login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        email = request.form.get('email','')
        password = request.form.get('password','')
        if not email or not password:
            flash('Email and password required', 'error')
            return redirect(url_for('register'))
        if User.query.filter_by(email=email).first():
            flash('Email already used', 'error')
            return redirect(url_for('register'))
        base = email.split('@')[0][:20] or 'user'
        username = base
        i = 0
        while User.query.filter_by(username=username).first():
            i += 1
            username = f"{base}{i}"[:30]
        user = User(email=email, username=username, password_hash=generate_password_hash(password))
        db.session.add(user)
        db.session.commit()
        login_user(user)
        return redirect(url_for('home'))
    return render_template('register.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    if request.method == 'POST':
        current_user.username = request.form.get('username', current_user.username)
        current_user.avatar_url = request.form.get('avatar_url', current_user.avatar_url)
        current_user.bio = request.form.get('bio', current_user.bio)
        db.session.commit()
        flash('Profile updated', 'info')
        return redirect(url_for('profile'))
    followers_count = db.session.execute(db.select(db.func.count()).select_from(followers).where(followers.c.following_id == current_user.id)).scalar()
    following_count = db.session.execute(db.select(db.func.count()).select_from(followers).where(followers.c.follower_id == current_user.id)).scalar()
    follower_rows = db.session.execute(db.select(User).join(followers, followers.c.follower_id == User.id).where(followers.c.following_id == current_user.id)).scalars().all()
    following_rows = db.session.execute(db.select(User).join(followers, followers.c.following_id == User.id).where(followers.c.follower_id == current_user.id)).scalars().all()
    my_posts = Post.query.filter_by(user_id=current_user.id).order_by(Post.created_at.desc()).all()
    return render_template('profile.html',
                           followers_count=followers_count,
                           following_count=following_count,
                           followers_list=follower_rows,
                           following_list=following_rows,
                           my_posts=my_posts)

@app.route('/user/<username>')
@login_required
def user_profile(username):
    user = User.query.filter_by(username=username).first_or_404()
    if user.id == current_user.id:
        return redirect(url_for('profile'))
    user_posts = Post.query.filter_by(user_id=user.id).order_by(Post.created_at.desc()).all()
    followers_count = db.session.execute(db.select(func.count()).select_from(followers).where(followers.c.following_id == user.id)).scalar()
    following_count = db.session.execute(db.select(func.count()).select_from(followers).where(followers.c.follower_id == user.id)).scalar()
    follower_rows = db.session.execute(db.select(User).join(followers, followers.c.follower_id == User.id).where(followers.c.following_id == user.id)).scalars().all()
    following_rows = db.session.execute(db.select(User).join(followers, followers.c.following_id == User.id).where(followers.c.follower_id == user.id)).scalars().all()
    is_following = db.session.execute(
        db.select(followers).where(
            followers.c.follower_id == current_user.id,
            followers.c.following_id == user.id
        )
    ).first() is not None
    return render_template('user_profile.html',
                           user=user,
                           posts=user_posts,
                           followers_count=followers_count,
                           following_count=following_count,
                           followers_list=follower_rows,
                           following_list=following_rows,
                           is_following=is_following)


@app.route('/discover')
@login_required
def discover():
    q = request.args.get('q', '').strip()
    query = User.query.filter(User.id != current_user.id)
    if q:
        query = query.filter(User.username.like(f"%{q}%"))
    users = query.order_by(User.username.asc()).limit(50).all()
    following_ids = set(db.session.execute(db.select(followers.c.following_id).where(followers.c.follower_id == current_user.id)).scalars().all())
    return render_template('discover.html', users=users, q=q, following_ids=following_ids)

@app.route('/follow/<int:user_id>', methods=['POST'])
@login_required
def follow(user_id: int):
    if user_id == current_user.id:
        return redirect(request.referrer or url_for('discover'))
    user_to_follow = User.query.get_or_404(user_id)
    exists = db.session.execute(db.select(followers).where(followers.c.follower_id == current_user.id, followers.c.following_id == user_id,)).first()
    if exists:
        db.session.execute(followers.delete().where(followers.c.follower_id == current_user.id, followers.c.following_id == user_id,))
        Notification.query.filter_by(user_id=user_id, actor_id=current_user.id, type='follow').delete()
    else:
        db.session.execute(followers.insert().values(follower_id=current_user.id, following_id=user_id))
        notif = Notification(user_id=user_id, actor_id=current_user.id, type='follow')
        db.session.add(notif)
        notification_data = {
            "title": "You have a new follower!",
            "body": f"{current_user.username} is now following you.",
            "url": url_for('profile'),
            "sound": True
        }
        for sub in user_to_follow.subscriptions:
            send_web_push(sub.subscription_json, notification_data)
    db.session.commit()
    return redirect(request.referrer or url_for('discover'))

def _can_chat_with(current_id: int, other_id: int) -> bool:
    exists = db.session.execute(db.select(followers).where((followers.c.follower_id == current_id) & (followers.c.following_id == other_id))).first()
    if exists:
        return True
    exists2 = db.session.execute(db.select(followers).where((followers.c.follower_id == other_id) & (followers.c.following_id == current_id))).first()
    return bool(exists2)

@app.route('/chat')
@login_required
def chat_list():
    followings = db.session.execute(db.select(User).join(followers, followers.c.following_id == User.id).where(followers.c.follower_id == current_user.id)).scalars().all()
    followers_only = db.session.execute(db.select(User).join(followers, followers.c.follower_id == User.id).where(followers.c.following_id == current_user.id)).scalars().all()
    by_id = {u.id: u for u in followings}
    for u in followers_only:
        by_id.setdefault(u.id, u)
    users = list(by_id.values())
    previews = {}
    for u in users:
        last = (Message.query.filter(
            db.or_(
                db.and_(Message.from_user_id == current_user.id, Message.to_user_id == u.id),
                db.and_(Message.from_user_id == u.id, Message.to_user_id == current_user.id)
            )
        ).order_by(Message.created_at.desc()).first())
        previews[u.id] = last
    def sort_key(user):
        last_message = previews.get(user.id)
        if last_message and last_message.created_at:
            dt = last_message.created_at
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt
        return datetime.min.replace(tzinfo=timezone.utc)
    users.sort(key=sort_key, reverse=True)
    return render_template('chat_list.html', users=users, previews=previews)

@app.route('/chat/<int:other_id>', methods=['GET', 'POST'])
@login_required
def chat_thread(other_id: int):
    other = User.query.get_or_404(other_id)
    if not _can_chat_with(current_user.id, other_id):
        flash('You can only chat with followers/following users', 'error')
        return redirect(url_for('chat_list'))
    if request.method == 'POST':
        content = request.form.get('content', '').strip()
        if content:
            msg = Message(from_user_id=current_user.id, to_user_id=other_id, content=content)
            db.session.add(msg)
            db.session.commit()
            notification_data = {
                "title": f"New Message from {current_user.username}",
                "body": content,
                "url": url_for('chat_thread', other_id=current_user.id, _external=True),
                "sound": True
            }
            for sub in other.subscriptions:
                send_web_push(sub.subscription_json, notification_data)
            return jsonify({
                'success': True,
                'message': {
                    'id': msg.id,
                    'fromUserId': msg.from_user_id,
                    'toUserId': msg.to_user_id,
                    'content': msg.content,
                    'createdAt': msg.created_at.isoformat() if msg.created_at else None,
                    'seenAt': msg.seen_at.isoformat() if msg.seen_at else None,
                }
            })
        return jsonify({'success': False, 'error': 'Content cannot be empty'}), 400
    db.session.execute(db.update(Message).where((Message.from_user_id == other_id) & (Message.to_user_id == current_user.id) & (Message.seen_at.is_(None))).values(seen_at=datetime.now(timezone.utc)))
    db.session.commit()
    msgs = (Message.query.filter(db.or_(db.and_(Message.from_user_id == current_user.id, Message.to_user_id == other_id),db.and_(Message.from_user_id == other_id, Message.to_user_id == current_user.id),),Message.is_deleted.is_(False)).order_by(Message.created_at.asc(), Message.id.asc()).all())
    online = False
    last_seen = None
    if other.last_active:
        last_seen = other.last_active
        try:
            online = (datetime.now(timezone.utc) - other.last_active) <= timedelta(seconds=60)
        except Exception:
            online = False
    last_own = next((m for m in reversed(msgs) if m.from_user_id == current_user.id), None)
    own_seen = bool(last_own and last_own.seen_at)
    return render_template('chat_thread.html', other=other, messages=msgs, online=online, last_seen=last_seen, own_seen=own_seen)

@app.route('/chat/<int:other_id>/poll')
@login_required
def chat_poll(other_id: int):
    if not _can_chat_with(current_user.id, other_id):
        return jsonify([])
    since = request.args.get('since')
    q = Message.query.filter(db.or_(db.and_(Message.from_user_id == current_user.id, Message.to_user_id == other_id),db.and_(Message.from_user_id == other_id, Message.to_user_id == current_user.id),))
    if since:
        try:
            last_id = int(since)
            q = q.filter(Message.id > last_id)
        except:
            pass
    db.session.execute(db.update(Message).where((Message.from_user_id == other_id)& (Message.to_user_id == current_user.id)& (Message.seen_at.is_(None))).values(seen_at=datetime.now(timezone.utc)))
    db.session.commit()
    msgs = q.filter(Message.is_deleted.is_(False)).order_by(Message.created_at.asc(), Message.id.asc()).all()
    return jsonify([{'id': m.id,'fromUserId': m.from_user_id,'toUserId': m.to_user_id,'content': ('(unsent)' if m.is_deleted else m.content),'createdAt': m.created_at.isoformat() if m.created_at else None,'seenAt': m.seen_at.isoformat() if m.seen_at else None,}for m in msgs])

@app.route('/chat/<int:other_id>/unsend/<int:message_id>', methods=['POST'])
@login_required
def chat_unsend(other_id: int, message_id: int):
    m = Message.query.get_or_404(message_id)
    if m.from_user_id != current_user.id or m.to_user_id not in (other_id, ):
        flash('Cannot unsend this message', 'error')
        return redirect(url_for('chat_thread', other_id=other_id))
    m.is_deleted = True
    m.content = '(unsent)'
    db.session.commit()
    return redirect(url_for('chat_thread', other_id=other_id))

@app.route('/notifications')
@login_required
def notifications():
    unread_notifications = Notification.query.filter_by(user_id=current_user.id, is_read=False).order_by(Notification.created_at.desc()).all()
    read_notifications = Notification.query.filter_by(user_id=current_user.id, is_read=True).order_by(Notification.created_at.desc()).limit(20).all()
    following_rows = db.session.execute(
        db.select(followers.c.following_id).where(followers.c.follower_id == current_user.id)
    ).scalars().all()
    following_ids = set(following_rows)
    if unread_notifications:
        for notif in unread_notifications:
            notif.is_read = True
        db.session.commit()
    all_notifications = unread_notifications + read_notifications
    return render_template(
        'notifications.html',
        notifications=all_notifications,
        following_ids=following_ids
    )

@app.route('/vapid-public-key')
@login_required
def get_vapid_public_key():
    return jsonify({'public_key': VAPID_PUBLIC_KEY})

@app.route('/save-subscription', methods=['POST'])
@login_required
def save_subscription():
    subscription_data = request.json
    if not subscription_data:
        return jsonify({'error': 'No subscription data received'}), 400
    sub_json = json.dumps(subscription_data, sort_keys=True)
    existing = PushSubscription.query.filter_by(user_id=current_user.id, subscription_json=sub_json).first()
    if not existing:
        new_sub = PushSubscription(user_id=current_user.id, subscription_json=sub_json)
        db.session.add(new_sub)
        db.session.commit()
    return jsonify({'success': True})


# --- ADMIN ROUTES ---
@app.route('/admin')
@login_required
@admin_required
def admin_dashboard():
    users = User.query.order_by(User.id).all()
    user_stats = {}
    for user in users:
        followers_count = db.session.execute(db.select(func.count()).select_from(followers).where(followers.c.following_id == user.id)).scalar()
        following_count = db.session.execute(db.select(func.count()).select_from(followers).where(followers.c.follower_id == user.id)).scalar()
        user_stats[user.id] = {
            'followers': followers_count,
            'following': following_count
        }
    return render_template('admin/admin_dashboard.html', users=users, user_stats=user_stats)

@app.route('/admin/user/<int:user_id>')
@login_required
@admin_required
def admin_user_detail(user_id):
    user = User.query.get_or_404(user_id)
    user_posts = Post.query.filter_by(user_id=user.id).order_by(Post.created_at.desc()).all()
    follower_rows = db.session.execute(db.select(User).join(followers, followers.c.follower_id == User.id).where(followers.c.following_id == user.id)).scalars().all()
    following_rows = db.session.execute(db.select(User).join(followers, followers.c.following_id == User.id).where(followers.c.follower_id == user.id)).scalars().all()
    return render_template('admin/admin_user_detail.html',
                           user=user,
                           posts=user_posts,
                           followers_list=follower_rows,
                           following_list=following_rows)

@app.route('/admin/post/<int:post_id>/delete', methods=['POST'])
@login_required
@admin_required
def admin_delete_post(post_id):
    post = Post.query.get_or_404(post_id)
    user_id_to_redirect = post.user_id
    Comment.query.filter_by(post_id=post.id).delete()
    Like.query.filter_by(post_id=post.id).delete()
    Notification.query.filter_by(related_id=post.id, type='like').delete()
    Notification.query.filter_by(related_id=post.id, type='comment').delete()
    db.session.delete(post)
    db.session.commit()
    flash(f'Post {post.id} by {post.author.username} has been deleted.', 'info')
    return redirect(url_for('admin_user_detail', user_id=user_id_to_redirect))
# --- END ADMIN ROUTES ---


if __name__ == '__main__':
    with app.app_context():
        db.create_all()
        setup_admin()
    app.run(debug=True, port=5000)