(() => {
    document.addEventListener('alpine:init', () => {
        let hlsInstance = null;
        let loadId = 0;
        const MAX_PLAYBACK_REFRESHES = 3;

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
                    const audio = document.getElementById('persistent-audio-player');
                    await this.loadPlaybackSource(
                        playbackApiUrl,
                        audio,
                        currentLoadId,
                        0,
                    );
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

            async loadPlaybackSource(playbackApiUrl, audio, currentLoadId, refreshCount) {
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

                const resumePosition = audio.currentTime;

                if (window.Hls && window.Hls.isSupported()) {
                    hlsInstance = new window.Hls();
                    hlsInstance.loadSource(track.manifest_url);
                    hlsInstance.attachMedia(audio);
                    hlsInstance.on(window.Hls.Events.ERROR, async (_event, data) => {
                        const responseStatus = data.response?.code;
                        const authorizationFailure = [401, 403].includes(responseStatus);

                        if (
                            !authorizationFailure
                            || !data.fatal
                            || currentLoadId !== loadId
                        ) {
                            if (data.fatal && currentLoadId === loadId) {
                                this.statusMessage = 'Unable to load this audio stream.';
                            }
                            return;
                        }

                        if (refreshCount >= MAX_PLAYBACK_REFRESHES) {
                            this.statusMessage = 'Your playback session expired. Please try again.';
                            return;
                        }

                        this.statusMessage = 'Refreshing playback session…';
                        hlsInstance.destroy();
                        hlsInstance = null;

                        try {
                            await this.loadPlaybackSource(
                                playbackApiUrl,
                                audio,
                                currentLoadId,
                                refreshCount + 1,
                            );
                            audio.currentTime = resumePosition;
                        } catch (error) {
                            if (currentLoadId === loadId) {
                                console.error('Failed to refresh playback session.', error);
                                this.statusMessage = 'Unable to refresh the audio stream.';
                            }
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
            },
        });
    });
})();
