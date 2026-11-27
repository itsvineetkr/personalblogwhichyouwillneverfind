import os
import shutil
import uuid
import io
import zipfile
import hashlib
from pathlib import Path
from backup import parse_backup, MAX_ARCHIVE_SIZE
from fastapi import FastAPI, Request, Form, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import StreamingResponse
from dotenv import load_dotenv
import markdown

# Load environment variables before initializing the database client.
load_dotenv()
import database

ADMIN_PASSWORD = os.getenv("BLOG_ADMIN_PASSWORD", "admin123")

app = FastAPI(title="Monochrome Blog")

# Ensure static directories exist
os.makedirs("static/css", exist_ok=True)
os.makedirs("static/js", exist_ok=True)
os.makedirs("static/uploads", exist_ok=True)

# Mount static files
app.mount("/static", StaticFiles(directory="static"), name="static")

# Setup Jinja2 templates
templates = Jinja2Templates(directory="templates")

# Change asset URLs whenever their contents change so deployments bypass stale caches.
asset_urls = {}
for asset_name in ("css/style.css", "js/editor.js", "js/admin.js", "js/analytics.js"):
    digest = hashlib.sha256(Path("static", asset_name).read_bytes()).hexdigest()[:12]
    asset_urls[asset_name] = f"/static/{asset_name}?v={digest}"
templates.env.globals["asset_urls"] = asset_urls

# Markdown filter for templates
def render_markdown(text: str) -> str:
    if not text:
        return ""
    return markdown.markdown(text, extensions=["fenced_code", "tables"])

templates.env.filters["markdown"] = render_markdown

# Authentication Helper
def is_authenticated(request: Request) -> bool:
    return request.cookies.get("admin_password") == ADMIN_PASSWORD

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    posts = await database.get_posts()
    return templates.TemplateResponse(request=request, name="index.html", context={"request": request, "posts": posts}
    )

@app.get("/post/{slug}", response_class=HTMLResponse)
async def view_post(request: Request, slug: str):
    post = await database.get_post_by_slug(slug)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return templates.TemplateResponse(request=request, name="post.html", context={"request": request, "post": post}
    )

# Admin Dashboard & Login
@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    if is_authenticated(request):
        posts = await database.get_posts()
        return templates.TemplateResponse(request=request, name="admin.html", context={"request": request, "posts": posts, "authenticated": True}
        )
    return templates.TemplateResponse(request=request, name="admin.html", context={"request": request, "authenticated": False}
    )

@app.post("/admin")
async def admin_login(request: Request, password: str = Form(...)):
    if password == ADMIN_PASSWORD:
        response = RedirectResponse(url="/admin", status_code=303)
        response.set_cookie(key="admin_password", value=password, httponly=True)
        return response
    
    return templates.TemplateResponse(request=request, name="admin.html", context={"request": request, "authenticated": False, "error": "Incorrect password."}
    )

@app.get("/logout")
async def logout():
    response = RedirectResponse(url="/", status_code=303)
    response.delete_cookie(key="admin_password")
    return response

# Backup Download Zip route
@app.get("/admin/backup")
async def download_backup(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/admin", status_code=303)
        
    posts = await database.get_posts()
    
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "a", zipfile.ZIP_DEFLATED, False) as zip_file:
        # Write posts in posts/
        for post in posts:
            filename = f"posts/{post['slug']}.md"
            content = f"# {post['title']}\n"
            content += f"Date: {post['created_at']}\n"
            content += f"====================================\n\n"
            content += post['content']
            zip_file.writestr(filename, content)
            
        # Write uploaded images in uploads/
        upload_dir = "static/uploads"
        if os.path.exists(upload_dir):
            for root, _, files in os.walk(upload_dir):
                for file in files:
                    file_path = os.path.join(root, file)
                    zip_file.write(file_path, "uploads/" + os.path.relpath(file_path, upload_dir))
                    
    zip_buffer.seek(0)
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=blog_backup.zip"}
    )

@app.post("/admin/restore")
async def restore_backup(request: Request, file: UploadFile = File(...)):
    if not is_authenticated(request):
        return JSONResponse(status_code=401, content={"error": "Please sign in before restoring a backup."})
    try:
        data = await file.read(MAX_ARCHIVE_SIZE + 1)
        posts, uploads = parse_backup(data)
        upload_root = Path("static/uploads").resolve()
        # Validate every destination before changing any data.
        for relative, _ in uploads:
            destination = upload_root.joinpath(*relative.parts)
            if not destination.resolve().is_relative_to(upload_root):
                raise ValueError("An upload path points outside the uploads directory.")
            if any(parent.exists() and not parent.is_dir() for parent in destination.parents):
                raise ValueError("An upload folder conflicts with an existing file.")
            if destination.exists() and not destination.is_file():
                raise ValueError("An upload path conflicts with an existing directory.")
        restored = await database.restore_posts(posts)
        image_count = 0
        for relative, contents in uploads:
            destination = upload_root.joinpath(*relative.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                with destination.open("xb") as output:
                    output.write(contents)
                image_count += 1
            except FileExistsError:
                pass
        return {"message": f"Restored {restored} posts and {image_count} files. Existing items were kept.", "restored": restored}
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    finally:
        await file.close()

# Write Post Page
@app.get("/write", response_class=HTMLResponse)
async def write_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/admin", status_code=303)
    return templates.TemplateResponse(request=request, name="editor.html", context={"request": request, "post": None, "action": "/write"}
    )

@app.post("/write")
async def create_post(
    request: Request,
    title: str = Form(...),
    content: str = Form(...)
):
    if not is_authenticated(request):
        return RedirectResponse(url="/admin", status_code=303)
    
    slug = await database.create_post(title, content)
    return RedirectResponse(url=f"/post/{slug}", status_code=303)

# Edit Post Page
@app.get("/edit/{slug}", response_class=HTMLResponse)
async def edit_page(request: Request, slug: str):
    if not is_authenticated(request):
        return RedirectResponse(url="/admin", status_code=303)
        
    post = await database.get_post_by_slug(slug)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return templates.TemplateResponse(request=request, name="editor.html", context={"request": request, "post": post, "action": f"/edit/{slug}"}
    )

@app.post("/edit/{slug}")
async def update_post(
    request: Request,
    slug: str,
    title: str = Form(...),
    content: str = Form(...)
):
    if not is_authenticated(request):
        return RedirectResponse(url="/admin", status_code=303)
        
    post = await database.get_post_by_slug(slug)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
        
    await database.update_post(slug, title, content)
    return RedirectResponse(url=f"/post/{slug}", status_code=303)

# Image Upload
@app.post("/upload-image")
async def upload_image(
    request: Request,
    file: UploadFile = File(...)
):
    if not is_authenticated(request):
        return JSONResponse(status_code=401, content={"error": "Unauthorized."})
        
    # Check if directory exists
    os.makedirs("static/uploads", exist_ok=True)
    
    # Generate unique filename to avoid collision
    ext = os.path.splitext(file.filename)[1]
    filename = f"{uuid.uuid4()}{ext}"
    file_path = os.path.join("static/uploads", filename)
    
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    return {"url": f"/static/uploads/{filename}"}


from analytics import register_analytics
register_analytics(app, templates, is_authenticated)
