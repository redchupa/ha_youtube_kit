// ==UserScript==
// @name         YouTube -> HA Watch Kit Webhook
// @match        https://www.youtube.com/watch*
// @grant        none
// @run-at       document-idle
// ==/UserScript==

// Copy your webhook URL from YouTube Watch Kit -> Backup / Import modal
const WEBHOOK_URL = 'https://YOUR_HA_URL/api/webhook/YOUR_WEBHOOK_ID';

function getVideoId() {
  const params = new URLSearchParams(location.search);
  return params.get('v');
}

function getTitle() {
  return document.querySelector('h1.ytd-watch-metadata yt-formatted-string')?.textContent?.trim()
    || document.title.replace(/ - YouTube$/, '').trim()
    || 'N/A';
}

function getChannel() {
  return document.querySelector('#channel-name a')?.textContent?.trim() || 'N/A';
}

let lastSent = null;
function send() {
  const videoId = getVideoId();
  if (!videoId || videoId === lastSent) return;
  lastSent = videoId;
  fetch(WEBHOOK_URL, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      video_id: videoId,
      title: getTitle(),
      channel: getChannel(),
      url: location.href,
    }),
  }).catch(() => {});
}

let prevUrl = location.href;
new MutationObserver(() => {
  if (location.href !== prevUrl) {
    prevUrl = location.href;
    lastSent = null;
    setTimeout(send, 3000);
  }
}).observe(document.body, { childList: true, subtree: true });

setTimeout(send, 3000);
