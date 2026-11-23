import os
import re
from datetime import datetime
from motor.motor_asyncio import AsyncIOMotorClient

MONGODB_URL = os.getenv("MONGODB_URL", "mongodb://localhost:27017/blog")

# Resolve DB name from URI
db_name = "blog"
try:
    # Try parsing db name from connection url (e.g. mongodb://host/dbname?params)
    parsed_path = MONGODB_URL.split("://")[-1].split("/")[-1]
    if "?" in parsed_path:
        parsed_name = parsed_path.split("?")[0]
    else:
        parsed_name = parsed_path
    if parsed_name:
        db_name = parsed_name
except Exception:
    pass

# Initialize Motor Async Client
client = AsyncIOMotorClient(MONGODB_URL)
db = client[db_name]
posts_collection = db["posts"]

def serialize_post(post):
    if not post:
        return None
    post_dict = dict(post)
    post_dict["id"] = str(post_dict["_id"])
    
    # Format created_at to string if it is a datetime object
    if "created_at" in post_dict:
        if isinstance(post_dict["created_at"], datetime):
            post_dict["created_at"] = post_dict["created_at"].strftime("%Y-%m-%d %H:%M:%S")
        else:
            post_dict["created_at"] = str(post_dict["created_at"])
    return post_dict

def generate_slug(title: str) -> str:
    slug = title.lower()
    slug = re.sub(r'[^a-z0-9\s-]', '', slug)
    slug = re.sub(r'[\s-]+', '-', slug)
    return slug.strip('-')

async def create_post(title: str, content: str) -> str:
    base_slug = generate_slug(title)
    if not base_slug:
        base_slug = "untitled"
    slug = base_slug
    counter = 1
    
    while True:
        existing = await posts_collection.find_one({"slug": slug})
        if not existing:
            break
        slug = f"{base_slug}-{counter}"
        counter += 1
        
    post_doc = {
        "title": title,
        "slug": slug,
        "content": content,
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow()
    }
    await posts_collection.insert_one(post_doc)
    return slug

async def get_posts():
    cursor = posts_collection.find().sort("created_at", -1)
    posts = []
    async for doc in cursor:
        posts.append(serialize_post(doc))
    return posts

async def get_post_by_slug(slug: str):
    doc = await posts_collection.find_one({"slug": slug})
    return serialize_post(doc)

async def update_post(slug: str, title: str, content: str):
    await posts_collection.update_one(
        {"slug": slug},
        {
            "$set": {
                "title": title,
                "content": content,
                "updated_at": datetime.utcnow()
            }
        }
    )


async def restore_posts(posts):
    """Idempotently import missing posts while preserving original dates and URLs."""
    restored = 0
    for post in posts:
        result = await posts_collection.update_one(
            {"slug": post["slug"]},
            {"$setOnInsert": {**post, "updated_at": post["created_at"]}},
            upsert=True,
        )
        restored += result.upserted_id is not None
    return restored
