(() => {
    const player = document.getElementById('player');
    const title = document.getElementById('track-title');
    const status = document.getElementById('track-status');
    const audio = document.getElementById('audio-player');

    async function loadTrack() {
        try {
            const response = await fetch(player.dataset.playbackApiUrl, {
                credentials: 'same-origin',
                headers: { Accept: 'application/json' },
            });

            if (!response.ok) {
                throw new Error(`Playback API returned ${response.status}`);
            }

            const track = await response.json();
            title.textContent = track.title;

            if (track.status !== 'READY' || !track.manifest_url) {
                status.textContent = track.status === 'FAILED'
                    ? 'Processing failed. This track is unavailable.'
                    : `This track is ${track.status.toLowerCase()}. Refresh this page later.`;
                return;
            }

            status.textContent = 'Ready to play';
            audio.hidden = false;

            if (window.Hls && Hls.isSupported()) {
                const hls = new Hls();
                hls.loadSource(track.manifest_url);
                hls.attachMedia(audio);
                hls.on(Hls.Events.ERROR, (_event, data) => {
                    if (data.fatal) {
                        status.textContent = 'Unable to load this audio stream.';
                    }
                });
            } else if (audio.canPlayType('application/vnd.apple.mpegurl')) {
                audio.src = track.manifest_url;
            } else {
                status.textContent = 'This browser does not support HLS playback.';
                audio.hidden = true;
            }
        } catch (error) {
            console.error('Failed to load podcast track.', error);
            status.textContent = 'Could not load this track. Please try again later.';
        }
    }

    loadTrack();
})();
