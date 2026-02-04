/**
 * AuraNet PWA Registration & Client Logic
 */

// Register the Service Worker
if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
        navigator.serviceWorker.register('/sw.js')
            .then(reg => console.log('AuraNet Service Worker registered.'))
            .catch(err => console.log('AuraNet Service Worker registration failed:', err));
    });
}

// Installation Logic
let deferredPrompt;
window.addEventListener('beforeinstallprompt', (e) => {
    // Prevent the default browser prompt
    e.preventDefault();
    deferredPrompt = e;
    console.log('AuraNet is installable.');
    
    // You could show a custom install button here if you like
});

// Optional: Function to trigger install from a button click
function triggerInstall() {
    if (deferredPrompt) {
        deferredPrompt.prompt();
        deferredPrompt.userChoice.then((choiceResult) => {
            if (choiceResult.outcome === 'accepted') {
                console.log('User installed AuraNet');
            }
            deferredPrompt = null;
        });
    }
}