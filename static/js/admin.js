const form = document.getElementById('restore-form');
form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = document.getElementById('restore-button');
    const status = document.getElementById('restore-status');
    const file = document.getElementById('backup-file').files[0];
    status.hidden = false;
    status.className = 'notice';
    if (!file || file.size > 50 * 1024 * 1024) {
        status.textContent = 'Choose a backup ZIP smaller than 50 MB.';
        status.className = 'error-banner';
        return;
    }
    button.disabled = true;
    button.textContent = 'Restoring…';
    status.textContent = 'Restoring your posts and files. Please keep this page open.';
    try {
        const response = await fetch(form.action, {method: 'POST', body: new FormData(form)});
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Restore could not finish. Please try again.');
        status.textContent = result.message + ' ';
        const refresh = document.createElement('a');
        refresh.href = '/admin';
        refresh.textContent = 'Refresh your posts';
        status.appendChild(refresh);
        form.reset();
    } catch (error) {
        status.className = 'error-banner';
        status.textContent = error.message;
    } finally {
        button.disabled = false;
        button.textContent = 'Restore backup';
    }
});
