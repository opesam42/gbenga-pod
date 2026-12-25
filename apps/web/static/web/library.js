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
            uploadNeedsRetry: false,
            uploadTrayOpen: false,
            activeSection: 'all',
            error: '',
            refreshError: '',
            trackPendingDeletion: null,
            isDeleting: false,
            deleteError: '',
            requeueingIds: {},
            trackErrors: {},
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

            async requeueTrack(track) {
                const trackId = track.id;
                if (this.requeueingIds[trackId]) {
                    return;
                }

                const requeueUrlPattern = this.$root.dataset.requeueTrackUrlPattern;
                if (!requeueUrlPattern) {
                    console.error('requeueTrackUrlPattern is missing from root dataset.');
                    return;
                }
                const requeueUrl = requeueUrlPattern.replace(
                    '00000000-0000-0000-0000-000000000000',
                    trackId,
                );

                this.requeueingIds = { ...this.requeueingIds, [trackId]: true };
                this.trackErrors = { ...this.trackErrors, [trackId]: '' };

                try {
                    const updatedTrack = await window.podcastApi.request(
                        requeueUrl,
                        { method: 'POST' },
                        this.config,
                    );
                    this.tracks = this.tracks.map((existing) =>
                        existing.id === trackId ? updatedTrack : existing
                    );
                    this.processTrackLinks();
                    // The track is PENDING again: poll until it is READY or FAILED.
                    this.schedulePolling();
                } catch (error) {
                    if (error instanceof window.podcastApi.ApiError) {
                        if (error.status === 401) {
                            window.location.replace(this.$root.dataset.authUrl);
                            return;
                        }
                        if (error.status === 409) {
                            this.trackErrors = {
                                ...this.trackErrors,
                                [trackId]: error.data?.detail || 'This track can no longer be retried.',
                            };
                            // The backend may have changed the track (e.g. source file
                            // missing → no longer retryable), so reload the list.
                            try {
                                await this.refreshTracks();
                            } catch (refreshError) {
                                console.error('Failed to refresh tracks after requeue conflict.', refreshError);
                            }
                            return;
                        }
                        if (error.status === 503) {
                            this.trackErrors = {
                                ...this.trackErrors,
                                [trackId]: 'Processing queue is busy. Try again in a moment.',
                            };
                            return;
                        }
                    }
                    console.error('Failed to requeue track.', error);
                    this.trackErrors = {
                        ...this.trackErrors,
                        [trackId]: 'Could not retry this track. Please try again.',
                    };
                } finally {
                    const { [trackId]: _done, ...rest } = this.requeueingIds;
                    this.requeueingIds = rest;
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
                this.uploadNeedsRetry = false;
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

                        // 202 + FAILED: the file is in storage but the queue was down.
                        // The response is then the full track (can_requeue, detail).
                        track = completeResponse?.status === 'FAILED'
                            ? completeResponse
                            : {
                                id: track_id,
                                title: file.name,
                                status: completeResponse.status || 'PENDING',
                                can_requeue: false,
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
                    if (track?.status === 'FAILED') {
                        // Saved, but processing could not be queued: the user can Retry.
                        this.uploadSuccess = track.detail
                            || "Uploaded, but processing couldn't start. Use Retry on the track.";
                        this.uploadNeedsRetry = true;
                        this.activeSection = 'failed';
                    } else {
                        this.uploadSuccess = 'Upload complete · processing started';
                        this.activeSection = 'processing';
                        this.schedulePolling();
                    }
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
                    // The server may still have created a (FAILED) track before
                    // erroring: reload so it shows up instead of vanishing.
                    try {
                        await this.refreshTracks();
                    } catch (refreshError) {
                        console.error('Failed to refresh tracks after upload error.', refreshError);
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

                // detail before title: error bodies that carry a whole track
                // (e.g. 404 from upload/complete) have a plain-string `title`.
                const detail = data?.detail || data?.non_field_errors;
                if (detail) {
                    return Array.isArray(detail) ? detail.join(' ') : String(detail);
                }

                const titleErrors = data?.title;
                if (Array.isArray(titleErrors)) {
                    return titleErrors.join(' ');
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
