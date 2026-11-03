(() => {
    document.addEventListener('alpine:init', () => {
        Alpine.data('authPage', () => ({
            mode: 'login',
            email: '',
            password: '',
            confirmPassword: '',
            errors: {},
            formError: '',
            submitting: false,
            checkingSession: true,

            get config() {
                const root = this.$root;
                return {
                    csrfUrl: root.dataset.csrfUrl,
                    refreshUrl: root.dataset.refreshUrl,
                    logoutUrl: root.dataset.logoutUrl,
                };
            },

            async init() {
                try {
                    await window.podcastApi.request(
                        this.$root.dataset.currentUserUrl,
                        {},
                        this.config,
                    );
                    window.location.replace(this.$root.dataset.libraryUrl);
                } catch (error) {
                    if (!(error instanceof window.podcastApi.ApiError) || error.status !== 401) {
                        this.formError = 'Could not check your session. You can still try signing in.';
                    }
                } finally {
                    this.checkingSession = false;
                }
            },

            toggleMode() {
                this.mode = this.mode === 'login' ? 'register' : 'login';
                this.password = '';
                this.confirmPassword = '';
                this.errors = {};
                this.formError = '';
            },

            clearFieldError(field) {
                delete this.errors[field];
                this.formError = '';
            },

            validate() {
                this.errors = {};
                this.formError = '';

                if (!this.email.trim()) {
                    this.errors.email = 'Enter your email address.';
                }
                if (!this.password) {
                    this.errors.password = 'Enter your password.';
                }
                if (this.mode === 'register') {
                    if (!this.confirmPassword) {
                        this.errors.confirm_password = 'Confirm your password.';
                    } else if (this.password !== this.confirmPassword) {
                        this.errors.confirm_password = 'Passwords do not match.';
                    }
                }

                return Object.keys(this.errors).length === 0;
            },

            showApiErrors(data) {
                const fieldNames = ['email', 'password', 'confirm_password'];
                for (const field of fieldNames) {
                    if (data?.[field]) {
                        this.errors[field] = Array.isArray(data[field])
                            ? data[field].join(' ')
                            : String(data[field]);
                    }
                }

                const nonFieldError = data?.detail || data?.non_field_errors;
                if (nonFieldError) {
                    this.formError = Array.isArray(nonFieldError)
                        ? nonFieldError.join(' ')
                        : String(nonFieldError);
                } else if (!Object.keys(this.errors).length) {
                    this.formError = 'We could not complete that request. Please try again.';
                }
            },

            async submit() {
                if (this.submitting || !this.validate()) {
                    return;
                }

                this.submitting = true;
                this.email = this.email.trim();
                const isRegistration = this.mode === 'register';
                const endpoint = isRegistration
                    ? this.$root.dataset.registerUrl
                    : this.$root.dataset.loginUrl;
                const body = {
                    email: this.email.trim(),
                    password: this.password,
                };
                if (isRegistration) {
                    body.confirm_password = this.confirmPassword;
                }

                try {
                    await window.podcastApi.request(
                        endpoint,
                        { method: 'POST', body, auth: false },
                        this.config,
                    );
                    window.location.assign(this.$root.dataset.libraryUrl);
                } catch (error) {
                    if (error instanceof window.podcastApi.ApiError) {
                        this.showApiErrors(error.data);
                    } else {
                        this.formError = 'Could not reach Podwave. Check your connection and try again.';
                    }
                } finally {
                    this.submitting = false;
                }
            },
        }));
    });
})();
