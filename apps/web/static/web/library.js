(() => {
    document.addEventListener('alpine:init', () => {
        Alpine.data('trackLibrary', () => ({
            user: null,
            tracks: [],
            loading: true,
            loggingOut: false,
            error: '',

            get config() {
                const root = this.$root;
                return {
                    csrfUrl: root.dataset.csrfUrl,
                    refreshUrl: root.dataset.refreshUrl,
                    logoutUrl: root.dataset.logoutUrl,
                };
            },

            async init() {
                await this.load();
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
                    this.tracks = await window.podcastApi.request(
                        this.$root.dataset.tracksUrl,
                        {},
                        this.config,
                    );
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

            formatDate(value) {
                const date = new Date(value);
                if (Number.isNaN(date.getTime())) {
                    return 'Unknown date';
                }
                return new Intl.DateTimeFormat(undefined, {
                    dateStyle: 'medium',
                }).format(date);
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
