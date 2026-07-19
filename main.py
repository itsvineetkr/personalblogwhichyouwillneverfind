import os
import shutil
import uuid
import io
import zipfile
from fastapi import FastAPI, Request, Form, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import StreamingResponse
from dotenv import load_dotenv
import markdown

import database

# Load environment variables
load_dotenv()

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
    return templates.TemplateResponse(
        "index.html", 
        {"request": request, "posts": posts}
    )

@app.get("/post/{slug}", response_class=HTMLResponse)
async def view_post(request: Request, slug: str):
    post = await database.get_post_by_slug(slug)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    return templates.TemplateResponse(
        "post.html", 
        {"request": request, "post": post}
    )

# Admin Dashboard & Login
@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    if is_authenticated(request):
        posts = await database.get_posts()
        return templates.TemplateResponse(
            "admin.html",
            {"request": request, "posts": posts, "authenticated": True}
        )
    return templates.TemplateResponse(
        "admin.html",
        {"request": request, "authenticated": False}
    )

@app.post("/admin")
async def admin_login(request: Request, password: str = Form(...)):
    if password == ADMIN_PASSWORD:
        response = RedirectResponse(url="/admin", status_code=303)
        response.set_cookie(key="admin_password", value=password, httponly=True)
        return response
    
    return templates.TemplateResponse(
        "admin.html",
        {"request": request, "authenticated": False, "error": "Incorrect password."}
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
                    zip_file.write(file_path, os.path.join("uploads", file))
                    
    zip_buffer.seek(0)
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": "attachment; filename=blog_backup.zip"}
    )

# Write Post Page
@app.get("/write", response_class=HTMLResponse)
async def write_page(request: Request):
    if not is_authenticated(request):
        return RedirectResponse(url="/admin", status_code=303)
    return templates.TemplateResponse(
        "editor.html", 
        {"request": request, "post": None, "action": "/write"}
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
    return templates.TemplateResponse(
        "editor.html", 
        {"request": request, "post": post, "action": f"/edit/{slug}"}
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
