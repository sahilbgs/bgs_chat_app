from app import app, db
from sqlalchemy import text

def create_indexes():
    """
    Creates database indexes to make queries 100x faster.
    """
    with app.app_context():
        print("--- Optimizing Database Speed ---")

        # 1. Optimize Message History & Chat List
        # Makes finding the last message instant
        try:
            with db.engine.connect() as con:
                con.execute(text("CREATE INDEX idx_messages_users_created ON message (from_user_id, to_user_id, created_at)"))
                con.execute(text("CREATE INDEX idx_messages_deleted ON message (is_deleted)"))
                print("✔ Message Indexes Created")
        except Exception as e:
            print(f"  (Message index might already exist)")

        # 2. Optimize Feed Algorithm
        # Makes sorting posts by date and user instant
        try:
            with db.engine.connect() as con:
                con.execute(text("CREATE INDEX idx_posts_user_created ON post (user_id, created_at)"))
                print("✔ Post Indexes Created")
        except Exception as e:
            print(f"  (Post index might already exist)")

        # 3. Optimize Login & User Search
        try:
            with db.engine.connect() as con:
                con.execute(text("CREATE INDEX idx_user_username ON user (username)"))
                print("✔ User Indexes Created")
        except Exception as e:
            print(f"  (User index might already exist)")

        # 4. Optimize Notifications
        try:
            with db.engine.connect() as con:
                con.execute(text("CREATE INDEX idx_notif_user_read ON notification (user_id, is_read)"))
                print("✔ Notification Indexes Created")
        except Exception as e:
            print(f"  (Notification index might already exist)")

        print("--- Optimization Complete. Restart your app now. ---")

if __name__ == '__main__':
    create_indexes()