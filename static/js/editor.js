document.addEventListener("DOMContentLoaded", () => {
    const contentArea = document.getElementById("content");
    const previewArea = document.getElementById("preview-area");
    const insertImageBtn = document.getElementById("insert-image-btn");
    const imageFileInput = document.getElementById("image-file-input");

    // Live Preview Logic using marked.js
    function updatePreview() {
        if (typeof marked !== 'undefined') {
            const rawContent = contentArea.value;
            previewArea.innerHTML = marked.parse(rawContent);
        } else {
            previewArea.innerHTML = "<p>Preview unavailable: marked.js failed to load.</p>";
        }
    }

    contentArea.addEventListener("input", updatePreview);
    updatePreview(); // Initial render

    // Image Upload Logic
    insertImageBtn.addEventListener("click", () => {
        imageFileInput.click();
    });

    imageFileInput.addEventListener("change", async (e) => {
        const file = e.target.files[0];
        if (!file) return;

        const formData = new FormData();
        formData.append("file", file);

        insertImageBtn.innerText = "UPLOADING...";
        insertImageBtn.disabled = true;

        try {
            const response = await fetch("/upload-image", {
                method: "POST",
                body: formData
            });

            if (!response.ok) {
                const errData = await response.json();
                throw new Error(errData.error || "Upload failed");
            }

            const data = await response.json();
            
            // Insert markdown image template at current cursor position
            const cursorPosition = contentArea.selectionStart;
            const textBefore = contentArea.value.substring(0, cursorPosition);
            const textAfter = contentArea.value.substring(contentArea.selectionEnd, contentArea.value.length);
            
            const imageMarkdown = `\n<img src="${data.url}" width="100%" height="100%" alt="Uploaded Image">\n`;
            contentArea.value = textBefore + imageMarkdown + textAfter;
            
            // Refocus and place cursor after the image markdown
            contentArea.focus();
            const newCursorPos = cursorPosition + imageMarkdown.length;
            contentArea.setSelectionRange(newCursorPos, newCursorPos);
            
            // Update live preview
            updatePreview();
        } catch (error) {
            console.error("Image upload error:", error);
            alert(`UPLOAD_FAILED: ${error.message}`);
        } finally {
            insertImageBtn.innerText = "ADD_IMAGE";
            insertImageBtn.disabled = false;
            imageFileInput.value = ""; // Reset file input
        }
    });

    // Support drag and drop files onto the textarea
    contentArea.addEventListener("dragover", (e) => {
        e.preventDefault();
    });

    contentArea.addEventListener("drop", async (e) => {
        e.preventDefault();
        const files = e.dataTransfer.files;
        if (files.length > 0 && files[0].type.startsWith("image/")) {
            // Simulate file input trigger
            imageFileInput.files = files;
            const event = new Event('change');
            imageFileInput.dispatchEvent(event);
        }
    });
});
