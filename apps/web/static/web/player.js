(() => {
    document.addEventListener('alpine:init', () => {
        let hlsInstance = null;
        let loadId = 0;
        let networkRetryTimer = null;
        let onlineListener = null;
        const MAX_PLAYBACK_REFRESHES = 3;
        const MAX_NETWORK_RETRIES = 5;

        const clearNetworkRecovery = () => {
            if (networkRetryTimer) {
                clearTimeout(networkRetryTimer);
                networkRetryTimer = null;
            }
            if (onlineListener) {
                window.removeEventListener('online', onlineListener);
                onlineListener = null;
            }
        };

        Alpine.store('persistentPlayer', {
            trackTitle: '',
            statusMessage: '',
            playbackApiUrl: '',
            hasTrack: false,
            playable: false,
            loading: false,

            stopCurrentTrack() {
                clearNetworkRecovery();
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
                    let networkRetries = 0;
                    hlsInstance = new window.Hls();
                    hlsInstance.loadSource(track.manifest_url);
                    hlsInstance.attachMedia(audio);
                    hlsInstance.on(window.Hls.Events.FRAG_LOADED, () => {
                        if (currentLoadId !== loadId) {
                            return;
                        }
                        if (networkRetries > 0 || this.statusMessage !== 'Ready to play') {
                            networkRetries = 0;
                            clearNetworkRecovery();
                            this.statusMessage = 'Ready to play';
                        }
                    });
                    hlsInstance.on(window.Hls.Events.ERROR, async (_event, data) => {
                        if (!data.fatal || currentLoadId !== loadId) {
                            return;
                        }

                        const responseStatus = data.response?.code;
                        const authorizationFailure = [401, 403].includes(responseStatus);

                        if (!authorizationFailure) {
                            const isNetworkError = data.type === window.Hls.ErrorTypes.NETWORK_ERROR;
                            if (isNetworkError) {
                                clearNetworkRecovery();

                                const retryFromOnline = () => {
                                    networkRetries = 0;
                                    clearNetworkRecovery();
                                    this.statusMessage = 'Connection lost. Reconnecting…';
                                    if (currentLoadId === loadId && hlsInstance) {
                                        hlsInstance.startLoad();
                                    }
                                };

                                onlineListener = retryFromOnline;
                                window.addEventListener('online', onlineListener, { once: true });

                                if (networkRetries < MAX_NETWORK_RETRIES) {
                                    const delayMs = Math.min(2000 * (2 ** networkRetries), 16000);
                                    networkRetries += 1;
                                    this.statusMessage = 'Connection lost. Reconnecting…';
                                    networkRetryTimer = setTimeout(() => {
                                        clearNetworkRecovery();
                                        if (currentLoadId === loadId && hlsInstance) {
                                            hlsInstance.startLoad();
                                        }
                                    }, delayMs);
                                    return;
                                }

                                this.statusMessage = 'Offline. Will resume when connection returns.';
                                return;
                            }

                            this.statusMessage = 'Unable to load this audio stream.';
                            return;
                        }

                        if (refreshCount >= MAX_PLAYBACK_REFRESHES) {
                            this.statusMessage = 'Your playback session expired. Please try again.';
                            return;
                        }

                        clearNetworkRecovery();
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
