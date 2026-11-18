(() => {
    document.addEventListener('alpine:init', () => {
        Alpine.data('trackLibrary', () => ({
            user: null,
            tracks: [],
            loading: true,
            loggingOut: false,
            uploading: false,
            uploadProgress: 0,
            uploadFilename: '',
            uploadError: '',
            uploadSuccess: '',
            uploadTrayOpen: false,
            activeSection: 'all',
            error: '',
            refreshError: '',
            trackPendingDeletion: null,
            isDeleting: false,
            deleteError: '',
            pollTimer: null,
            polling: false,
            sections: [
                { id: 'all', label: 'All tracks' },
                { id: 'processing', label: 'Pending / processing' },
                { id: 'ready', label: 'Ready' },
                { id: 'failed', label: 'Failed' },
            ],

            get config() {
                const root = this.$root;
                return {
                    csrfUrl: root.dataset.csrfUrl,
                    refreshUrl: root.dataset.refreshUrl,
                    logoutUrl: root.dataset.logoutUrl,
                };
            },

            get filteredTracks() {
                if (this.activeSection === 'all') {
                    return this.tracks;
                }
                if (this.activeSection === 'processing') {
                    return this.tracks.filter((track) =>
                        ['UPLOADING', 'PENDING', 'PROCESSING'].includes(track.status)
                    );
                }
                return this.tracks.filter((track) => track.status === this.activeSection.toUpperCase());
            },

            get activeSectionLabel() {
                return this.sections.find((section) => section.id === this.activeSection)?.label || 'Your library';
            },

            async init() {
                await this.load();
                this.schedulePolling();
            },

            destroy() {
                if (this.pollTimer) {
                    window.clearTimeout(this.pollTimer);
                }
            },

            async load() {
                this.loading = true;
                this.error = '';
                try {
                    this.user = await window.podcastApi.request(
                        this.$root.dataset.currentUserUrl,
                        {},
                        this.config,
                    );
                    await this.refreshTracks();
                } catch (error) {
                    if (error instanceof window.podcastApi.ApiError && error.status === 401) {
                        window.location.replace(this.$root.dataset.authUrl);
                        return;
                    }
                    this.error = 'Your library could not be loaded. Please try again.';
                    console.error('Failed to load the track library.', error);
                } finally {
                    this.loading = false;
                }
            },

            async refreshTracks() {
                this.tracks = await window.podcastApi.request(
                    this.$root.dataset.tracksUrl,
                    {},
                    this.config,
                );
                this.processTrackLinks();
                this.refreshError = '';
            },

            processTrackLinks() {
                this.$nextTick(() => window.htmx.process(this.$root));
            },

            schedulePolling() {
                if (this.pollTimer) {
                    window.clearTimeout(this.pollTimer);
                    this.pollTimer = null;
                }

                const hasProcessingTracks = this.tracks.some((track) =>
                    ['UPLOADING', 'PENDING', 'PROCESSING'].includes(track.status)
                );
                if (!hasProcessingTracks) {
                    return;
                }

                this.pollTimer = window.setTimeout(async () => {
                    if (this.polling) {
                        this.schedulePolling();
                        return;
                    }

                    this.polling = true;
                    try {
                        await this.refreshTracks();
                    } catch (error) {
                        if (error instanceof window.podcastApi.ApiError && error.status === 401) {
                            window.location.replace(this.$root.dataset.authUrl);
                            return;
                        }
                        this.refreshError = 'Could not refresh processing statuses. Retrying shortly.';
                        console.error('Failed to refresh track statuses.', error);
                    } finally {
                        this.polling = false;
                        this.schedulePolling();
                    }
                }, 5000);
            },

            async logout() {
                if (this.loggingOut) {
                    return;
                }
                this.loggingOut = true;
                try {
                    await window.podcastApi.request(
                        this.$root.dataset.logoutUrl,
                        { method: 'POST', auth: false },
                        this.config,
                    );
                } catch (error) {
                    console.error('Logout request failed.', error);
                } finally {
                    window.location.replace(this.$root.dataset.authUrl);
                }
            },

            promptDelete(track) {
                this.trackPendingDeletion = track;
                this.deleteError = '';
            },

            cancelDelete() {
                if (this.isDeleting) {
                    return;
                }
                this.trackPendingDeletion = null;
                this.deleteError = '';
            },

            async executeDelete() {
                if (!this.trackPendingDeletion || this.isDeleting) {
                    return;
                }

                const trackToDelete = this.trackPendingDeletion;
                const trackId = trackToDelete.id;
                const deleteUrlPattern = this.$root.dataset.deleteTrackUrlPattern;

                if (!deleteUrlPattern) {
                    console.error('deleteTrackUrlPattern is missing from root dataset.');
                    return;
                }

                const deleteUrl = deleteUrlPattern.replace(
                    '00000000-0000-0000-0000-000000000000',
                    trackId
                );

                this.isDeleting = true;
                this.deleteError = '';

                // Optimistic UI: remember previous state and remove immediately
                const previousTracks = [...this.tracks];
                this.tracks = this.tracks.filter((t) => t.id !== trackId);

                try {
                    await window.podcastApi.request(
                        deleteUrl,
                        { method: 'DELETE' },
                        this.config,
                    );
                    this.trackPendingDeletion = null;
                } catch (error) {
                    console.error('Failed to delete track:', error);
                    // Rollback optimistic removal
                    this.tracks = previousTracks;
                    this.deleteError = 'Failed to delete track. Please try again.';
                } finally {
                    this.isDeleting = false;
                }
            },

            chooseFile() {
                if (!this.uploading) {
                    this.uploadError = '';
                    this.$refs.fileInput.click();
                }
            },

            async handleFileSelection(event) {
                const file = event.target.files?.[0];
                event.target.value = '';
                if (!file || this.uploading) {
                    return;
                }

                this.uploading = true;
                this.uploadProgress = 0;
                this.uploadFilename = file.name;
                this.uploadError = '';
                this.uploadSuccess = '';
                this.uploadTrayOpen = true;

                const usePresigned = this.$root.dataset.usePresigned === 'true';

                try {
                    let track = null;

                    if (usePresigned) {
                        // --- 1. PRESIGNED DIRECT TO S3/R2 FLOW ---
                        const initiateData = await window.podcastApi.request(
                            this.$root.dataset.initiateUploadUrl,
                            {
                                method: 'POST',
                                body: {
                                    filename: file.name,
                                    file_size: file.size,
                                    content_type: file.type || 'audio/mpeg',
                                    title: file.name,
                                },
                            },
                            this.config,
                        );

                        const { track_id, upload_url } = initiateData;

                        // Upload bytes directly to R2 / S3 with real-time percentage progress
                        await window.podcastApi.uploadToStorage(
                            upload_url,
                            file,
                            file.type || 'audio/mpeg',
                            (progress) => {
                                this.uploadProgress = progress;
                            },
                        );

                        // Confirm completion with backend to trigger Celery processing
                        const completePattern = this.$root.dataset.completeUploadUrlPattern || '/api/v1/tracks/00000000-0000-0000-0000-000000000000/upload/complete/';
                        const completeUrl = completePattern.replace(
                            '00000000-0000-0000-0000-000000000000',
                            track_id,
                        );

                        const completeResponse = await window.podcastApi.request(
                            completeUrl,
                            { method: 'POST' },
                            this.config,
                        );

                        track = {
                            id: track_id,
                            title: file.name,
                            status: completeResponse.status || 'PENDING',
                            created_at: new Date().toISOString(),
                            updated_at: new Date().toISOString(),
                            player_url: `/player/${track_id}/`,
                        };
                    } else {
                        // --- 2. LOCAL DEV MULTIPART FORM FLOW ---
                        const formData = new FormData();
                        formData.append('file', file);

                        track = await window.podcastApi.upload(
                            this.$root.dataset.uploadUrl,
                            formData,
                            this.config,
                            (progress) => {
                                this.uploadProgress = progress;
                            },
                        );
                    }

                    this.uploadProgress = 100;
                    if (track) {
                        this.tracks = [
                            track,
                            ...this.tracks.filter((existing) => existing.id !== track.id),
                        ];
                        this.processTrackLinks();
                    }
                    this.uploadSuccess = 'Upload complete · processing started';
                    this.activeSection = 'processing';
                    this.schedulePolling();
                } catch (error) {
                    if (error instanceof window.podcastApi.ApiError) {
                        if (error.status === 401) {
                            window.location.replace(this.$root.dataset.authUrl);
                            return;
                        }
                        this.uploadError = this.getUploadError(error.data);
                    } else {
                        this.uploadError = error.message || 'The upload was interrupted. Check your connection and try again.';
                        console.error('Audio upload failed.', error);
                    }
                } finally {
                    this.uploading = false;
                }
            },

            getUploadError(data) {
                const fileErrors = data?.file || data?.filename || data?.file_size || data?.content_type;
                if (fileErrors) {
                    return Array.isArray(fileErrors)
                        ? fileErrors.join(' ')
                        : String(fileErrors);
                }

                const titleErrors = data?.title;
                if (titleErrors) {
                    return Array.isArray(titleErrors)
                        ? titleErrors.join(' ')
                        : String(titleErrors);
                }

                const detail = data?.detail || data?.non_field_errors;
                if (detail) {
                    return Array.isArray(detail) ? detail.join(' ') : String(detail);
                }

                return 'The upload could not be completed. Please try again.';
            },

            formatDate(value) {
                const date = new Date(value);
                if (Number.isNaN(date.getTime())) {
                    return 'Unknown date';
                }
                return new Intl.DateTimeFormat(undefined, {
                    dateStyle: 'medium',
                }).format(date);
            },

            countFor(sectionId) {
                if (sectionId === 'all') {
                    return this.tracks.length;
                }
                if (sectionId === 'processing') {
                    return this.tracks.filter((track) =>
                        ['UPLOADING', 'PENDING', 'PROCESSING'].includes(track.status)
                    ).length;
                }
                return this.tracks.filter(
                    (track) => track.status === sectionId.toUpperCase(),
                ).length;
            },

            displayStatus(status) {
                return status === 'UPLOADING'
                    ? 'UPLOADING'
                    : status === 'PENDING'
                        ? 'PENDING'
                        : status;
            },

            dismissUploadTray() {
                if (!this.uploading) {
                    this.uploadTrayOpen = false;
                }
            },

            statusClass(status) {
                if (status === 'READY') {
                    return 'bg-emerald-400/10 text-emerald-300';
                }
                if (status === 'FAILED') {
                    return 'bg-rose-400/10 text-rose-300';
                }
                return 'bg-amber-400/10 text-amber-200';
            },
        }));
    });
})();
