(() => {
    document.addEventListener('alpine:init', () => {
        let hlsInstance = null;
        let loadId = 0;

        Alpine.store('persistentPlayer', {
            trackTitle: '',
            statusMessage: '',
            playbackApiUrl: '',
            hasTrack: false,
            playable: false,
            loading: false,

            stopCurrentTrack() {
                const audio = document.getElementById('persistent-audio-player');
                if (!audio) {
                    return;
                }

                if (hlsInstance) {
                    hlsInstance.destroy();
                    hlsInstance = null;
                }

                audio.pause();
                audio.removeAttribute('src');
                audio.load();
            },

            async loadTrack(playbackApiUrl) {
                if (this.playbackApiUrl === playbackApiUrl && this.hasTrack) {
                    return;
                }

                const currentLoadId = ++loadId;
                this.playbackApiUrl = playbackApiUrl;
                this.hasTrack = true;
                this.playable = false;
                this.loading = true;
                this.trackTitle = 'Loading track…';
                this.statusMessage = 'Loading track…';
                this.stopCurrentTrack();

                try {
                    const response = await fetch(playbackApiUrl, {
                        credentials: 'same-origin',
                        headers: { Accept: 'application/json' },
                    });

                    if (!response.ok) {
                        throw new Error(`Playback API returned ${response.status}`);
                    }

                    const track = await response.json();
                    if (currentLoadId !== loadId) {
                        return;
                    }

                    this.trackTitle = track.title;
                    if (track.status !== 'READY' || !track.manifest_url) {
                        this.statusMessage = track.status === 'FAILED'
                            ? 'Processing failed. This track is unavailable.'
                            : `This track is ${track.status.toLowerCase()}. Refresh this page later.`;
                        return;
                    }

                    const audio = document.getElementById('persistent-audio-player');
                    if (window.Hls && window.Hls.isSupported()) {
                        hlsInstance = new window.Hls();
                        hlsInstance.loadSource(track.manifest_url);
                        hlsInstance.attachMedia(audio);
                        hlsInstance.on(window.Hls.Events.ERROR, (_event, data) => {
                            if (data.fatal && currentLoadId === loadId) {
                                this.statusMessage = 'Unable to load this audio stream.';
                            }
                        });
                    } else if (audio.canPlayType('application/vnd.apple.mpegurl')) {
                        audio.src = track.manifest_url;
                    } else {
                        this.statusMessage = 'This browser does not support HLS playback.';
                        return;
                    }

                    this.playable = true;
                    this.statusMessage = 'Ready to play';
                } catch (error) {
                    if (currentLoadId !== loadId) {
                        return;
                    }
                    console.error('Failed to load podcast track.', error);
                    this.statusMessage = 'Could not load this track. Please try again later.';
                } finally {
                    if (currentLoadId === loadId) {
                        this.loading = false;
                    }
                }
            },
        });
    });
})();
