(function () {
    const STORAGE_API_KEY = 'movie_rec_api_base';
    const STORAGE_CLIENT_KEY = 'movie_rec_client_id';
    const STORAGE_OST_PREF = 'movie_rec_include_ost';
    const STORAGE_AUTH_TOKEN = 'movie_rec_auth_token';

    const TASTE_MODE_LABELS = {
        balanced: '취향 · 인기 균형',
        acclaimed: '고평점 명작 중심',
        popular: '대중 인기 트렌드',
        hidden_gem: '숨은 명작 발굴',
        latest: '최신 개봉작 중심',
    };

    const LANG_LABELS = {
        ko: '한국',
        en: '영미권',
        ja: '일본',
        fr: '프랑스',
        es: '스페인어권',
        zh: '중화권',
    };

    function getOrCreateClientId() {
        let cid = localStorage.getItem(STORAGE_CLIENT_KEY);
        if (!cid) {
            cid = (window.crypto && crypto.randomUUID)
                ? crypto.randomUUID()
                : 'client-' + Date.now() + '-' + Math.random().toString(36).slice(2, 10);
            localStorage.setItem(STORAGE_CLIENT_KEY, cid);
        }
        return cid;
    }

    function resolveInitialApiBase() {
        const params = new URLSearchParams(window.location.search);
        const fromQuery = params.get('api');
        if (fromQuery) {
            const cleaned = fromQuery.trim().replace(/\/+$/, '');
            localStorage.setItem(STORAGE_API_KEY, cleaned);
            return cleaned;
        }
        const saved = localStorage.getItem(STORAGE_API_KEY);
        if (saved) return saved.replace(/\/+$/, '');
        if (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') {
            return window.location.origin;
        }
        return 'http://localhost:5000';
    }

    const state = {
        apiBase: resolveInitialApiBase(),
        clientId: getOrCreateClientId(),
        authToken: localStorage.getItem(STORAGE_AUTH_TOKEN) || '',
        currentUser: null,
        googleClientId: null,
        googleInitializedFor: null,
        authMode: 'login',
        activeView: 'recommend', // 'recommend' | 'upcoming' | OTT provider_id string
        upcomingSort: 'date',    // 'date' | 'popularity'
        ottProviders: [],
        ottMapById: {},
        genres: [],
        genreMap: {},
        prefs: {
            preferred_genres: [],
            excluded_genres: [],
            preferred_providers: [],
            taste_mode: 'balanced',
            min_rating: 0,
            preferred_languages: [],
            year_from: null,
            year_to: null,
            exclude_wishlist: true,
            learned_genres: [],
        },
        draftPrefs: null,
        movies: [],
        watchedSearchCache: [],
        watchedSelectedMap: new Map(),
        wishSearchCache: [],
        wishSelectedMap: new Map(),
    };

    const els = {
        serverToggleBtn: document.getElementById('serverToggleBtn'),
        serverStatusText: document.getElementById('serverStatusText'),
        serverPanel: document.getElementById('serverPanel'),
        apiBaseInput: document.getElementById('apiBaseInput'),
        saveApiBtn: document.getElementById('saveApiBtn'),
        resetApiBtn: document.getElementById('resetApiBtn'),
        copyShareUrlBtn: document.getElementById('copyShareUrlBtn'),
        cacheMetricsGrid: document.getElementById('cacheMetricsGrid'),

        ottModeStrip: document.getElementById('ottModeStrip'),
        recommendControlsWrap: document.getElementById('recommendControlsWrap'),
        upcomingControlsBar: document.getElementById('upcomingControlsBar'),
        upSortDateBtn: document.getElementById('upSortDateBtn'),
        upSortPopBtn: document.getElementById('upSortPopBtn'),
        upcomingGenreSelect: document.getElementById('upcomingGenreSelect'),
        ottExcludeWatchedWrap: document.getElementById('ottExcludeWatchedWrap'),
        ottExcludeWatchedCheck: document.getElementById('ottExcludeWatchedCheck'),

        openPrefModalBtn: document.getElementById('openPrefModalBtn'),
        bannerOpenPrefBtn: document.getElementById('bannerOpenPrefBtn'),
        prefCountBadge: document.getElementById('prefCountBadge'),
        tasteSummaryContent: document.getElementById('tasteSummaryContent'),

        openWishlistModalBtn: document.getElementById('openWishlistModalBtn'),
        wishlistCountBadge: document.getElementById('wishlistCountBadge'),
        watchedModalBtn: document.getElementById('watchedModalBtn'),
        watchedCountBadge: document.getElementById('watchedCountBadge'),

        genreSelect: document.getElementById('genreSelect'),
        yearFromInput: document.getElementById('yearFromInput'),
        yearToInput: document.getElementById('yearToInput'),
        applyFilterBtn: document.getElementById('applyFilterBtn'),
        includeOstToggle: document.getElementById('includeOstToggle'),
        resultsSummary: document.getElementById('resultsSummary'),
        movieContainer: document.getElementById('movieContainer'),

        // 취향 모달
        prefModal: document.getElementById('prefModal'),
        closePrefModalBtn: document.getElementById('closePrefModalBtn'),
        prefOttChips: document.getElementById('prefOttChips'),
        prefGenreChips: document.getElementById('prefGenreChips'),
        exclGenreChips: document.getElementById('exclGenreChips'),
        tasteModeChips: document.getElementById('tasteModeChips'),
        prefLangChips: document.getElementById('prefLangChips'),
        prefMinRatingSelect: document.getElementById('prefMinRatingSelect'),
        prefYearFromInput: document.getElementById('prefYearFromInput'),
        prefYearToInput: document.getElementById('prefYearToInput'),
        prefExcludeWishlistCheck: document.getElementById('prefExcludeWishlistCheck'),
        learnedGenresNote: document.getElementById('learnedGenresNote'),
        resetPrefBtn: document.getElementById('resetPrefBtn'),
        savePrefBtn: document.getElementById('savePrefBtn'),

        // 시청 완료 모달
        watchedModal: document.getElementById('watchedModal'),
        closeWatchedModalBtn: document.getElementById('closeWatchedModalBtn'),
        clearAllWatchedBtn: document.getElementById('clearAllWatchedBtn'),
        watchedTabSearchBtn: document.getElementById('watchedTabSearchBtn'),
        watchedTabListBtn: document.getElementById('watchedTabListBtn'),
        watchedSearchPane: document.getElementById('watchedSearchPane'),
        watchedListPane: document.getElementById('watchedListPane'),
        watchedSearchForm: document.getElementById('watchedSearchForm'),
        watchedSearchInput: document.getElementById('watchedSearchInput'),
        watchedBatchBar: document.getElementById('watchedBatchBar'),
        watchedSelectedCountText: document.getElementById('watchedSelectedCountText'),
        watchedBatchAddBtn: document.getElementById('watchedBatchAddBtn'),
        watchedSearchResults: document.getElementById('watchedSearchResults'),
        watchedModalBody: document.getElementById('watchedModalBody'),

        // 보고 싶은 영화 모달
        wishlistModal: document.getElementById('wishlistModal'),
        closeWishlistModalBtn: document.getElementById('closeWishlistModalBtn'),
        clearAllWishlistBtn: document.getElementById('clearAllWishlistBtn'),
        wishTabListBtn: document.getElementById('wishTabListBtn'),
        wishTabSearchBtn: document.getElementById('wishTabSearchBtn'),
        wishListPane: document.getElementById('wishListPane'),
        wishSearchPane: document.getElementById('wishSearchPane'),
        wishlistModalBody: document.getElementById('wishlistModalBody'),
        wishSearchForm: document.getElementById('wishSearchForm'),
        wishSearchInput: document.getElementById('wishSearchInput'),
        wishBatchBar: document.getElementById('wishBatchBar'),
        wishSelectedCountText: document.getElementById('wishSelectedCountText'),
        wishBatchAddBtn: document.getElementById('wishBatchAddBtn'),
        wishSearchResults: document.getElementById('wishSearchResults'),

        // 로그인 모달
        authActionArea: document.getElementById('authActionArea'),
        authModal: document.getElementById('authModal'),
        closeAuthModalBtn: document.getElementById('closeAuthModalBtn'),
        googleBtnContainer: document.getElementById('googleBtnContainer'),
        googleStatusHint: document.getElementById('googleStatusHint'),
        tabLoginBtn: document.getElementById('tabLoginBtn'),
        tabRegisterBtn: document.getElementById('tabRegisterBtn'),
        emailAuthForm: document.getElementById('emailAuthForm'),
        nicknameFieldWrap: document.getElementById('nicknameFieldWrap'),
        authNicknameInput: document.getElementById('authNicknameInput'),
        authEmailInput: document.getElementById('authEmailInput'),
        authPasswordInput: document.getElementById('authPasswordInput'),
        authAlertBox: document.getElementById('authAlertBox'),
        authSubmitBtn: document.getElementById('authSubmitBtn'),

        // 계정 관리 모달
        accountModal: document.getElementById('accountModal'),
        closeAccountModalBtn: document.getElementById('closeAccountModalBtn'),
        accountEmailText: document.getElementById('accountEmailText'),
        accountBadgesRow: document.getElementById('accountBadgesRow'),
        accountAlertBox: document.getElementById('accountAlertBox'),
        accountProfileForm: document.getElementById('accountProfileForm'),
        accountNicknameInput: document.getElementById('accountNicknameInput'),
        saveProfileBtn: document.getElementById('saveProfileBtn'),
        accountPwHeading: document.getElementById('accountPwHeading'),
        accountPwHint: document.getElementById('accountPwHint'),
        accountPasswordForm: document.getElementById('accountPasswordForm'),
        currentPwWrap: document.getElementById('currentPwWrap'),
        currentPasswordInput: document.getElementById('currentPasswordInput'),
        newPasswordInput: document.getElementById('newPasswordInput'),
        confirmNewPasswordInput: document.getElementById('confirmNewPasswordInput'),
        savePasswordBtn: document.getElementById('savePasswordBtn'),
        accountDeleteForm: document.getElementById('accountDeleteForm'),
        deleteConfirmLabel: document.getElementById('deleteConfirmLabel'),
        deleteConfirmInput: document.getElementById('deleteConfirmInput'),
        deleteAccountBtn: document.getElementById('deleteAccountBtn'),

        // 영상 재생 모달
        videoModal: document.getElementById('videoModal'),
        videoModalTitle: document.getElementById('videoModalTitle'),
        videoIframe: document.getElementById('videoIframe'),
        videoExternalLink: document.getElementById('videoExternalLink'),
        closeVideoModalBtn: document.getElementById('closeVideoModalBtn'),
    };

    els.apiBaseInput.value = state.apiBase;
    els.includeOstToggle.checked = localStorage.getItem(STORAGE_OST_PREF) === 'true';

    function escapeHtml(str) {
        return String(str || '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function mediaImgAttrs(cacheRelPath, fallbackExternalUrl) {
        const primary = cacheRelPath ? `${state.apiBase}${cacheRelPath}` : (fallbackExternalUrl || '');
        const fb = fallbackExternalUrl || '';
        if (!fb || primary === fb) {
            return `src="${escapeHtml(primary)}"`;
        }
        return `src="${escapeHtml(primary)}" data-fb="${escapeHtml(fb)}" onerror="if(this.dataset.fb&&this.src!==this.dataset.fb){this.src=this.dataset.fb;}"`;
    }

    async function apiFetch(path, options = {}) {
        const url = `${state.apiBase}${path}`;
        const headers = Object.assign(
            { 'X-Client-Id': state.clientId },
            state.authToken ? { 'Authorization': `Bearer ${state.authToken}` } : {},
            options.headers || {}
        );
        const resp = await fetch(url, Object.assign({}, options, { headers }));
        let body = null;
        const ct = resp.headers.get('content-type') || '';
        if (ct.includes('application/json')) {
            body = await resp.json();
        }
        if (!resp.ok) {
            const err = new Error((body && body.error) || `HTTP ${resp.status}`);
            err.status = resp.status;
            err.payload = body;
            throw err;
        }
        return body;
    }

    // -------------------------
    // 인증 상태 관리
    // -------------------------

    function renderAuthHeader() {
        if (state.currentUser) {
            const name = state.currentUser.display_name || state.currentUser.email;
            const initial = (name || 'U').slice(0, 1).toUpperCase();
            const avatarHtml = state.currentUser.avatar_url
                ? `<img class="user-avatar" src="${escapeHtml(state.currentUser.avatar_url)}" alt="">`
                : `<span class="user-avatar" aria-hidden="true">${escapeHtml(initial)}</span>`;
            els.authActionArea.innerHTML = `
                <button type="button" id="userChipBtn" class="user-chip" title="${escapeHtml(state.currentUser.email)} (계정 관리 열기)">
                    ${avatarHtml}
                    <span>${escapeHtml(name)}</span>
                </button>
                <button type="button" id="openAccountModalBtn" class="btn">계정 관리</button>
                <button type="button" id="logoutBtn" class="btn">로그아웃</button>
            `;
            document.getElementById('userChipBtn').addEventListener('click', openAccountModal);
            document.getElementById('openAccountModalBtn').addEventListener('click', openAccountModal);
            document.getElementById('logoutBtn').addEventListener('click', handleLogout);
        } else {
            els.authActionArea.innerHTML = `
                <button type="button" id="openAuthModalBtn" class="btn btn-primary">로그인 / 회원가입</button>
            `;
            document.getElementById('openAuthModalBtn').addEventListener('click', openAuthModal);
        }
    }

    function setAuthAlert(message, kind = 'error') {
        if (!message) {
            els.authAlertBox.className = 'auth-alert';
            els.authAlertBox.textContent = '';
            return;
        }
        els.authAlertBox.className = `auth-alert ${kind}`;
        els.authAlertBox.textContent = message;
    }

    function setAccountAlert(message, kind = 'error') {
        if (!message) {
            els.accountAlertBox.className = 'auth-alert';
            els.accountAlertBox.textContent = '';
            return;
        }
        els.accountAlertBox.className = `auth-alert ${kind}`;
        els.accountAlertBox.textContent = message;
    }

    function populateAccountModal() {
        const u = state.currentUser;
        if (!u) return;

        els.accountEmailText.textContent = u.email || '';
        const badges = [];
        if (u.has_google) {
            badges.push('<span class="account-badge">Google 계정 연동됨</span>');
        }
        if (u.has_password) {
            badges.push('<span class="account-badge ok">이메일 비밀번호 설정됨</span>');
        } else {
            badges.push('<span class="account-badge">비밀번호 미설정 (Google 전용)</span>');
        }
        els.accountBadgesRow.innerHTML = badges.join('');

        els.accountNicknameInput.value = u.display_name || '';
        els.accountPasswordForm.reset();
        els.accountDeleteForm.reset();

        if (u.has_password) {
            els.accountPwHeading.textContent = '비밀번호 변경';
            els.accountPwHint.textContent = '기존 비밀번호를 확인한 뒤 새 비밀번호(8자 이상)로 변경합니다.';
            els.currentPwWrap.style.display = 'flex';
            els.deleteConfirmLabel.textContent = '본인 확인을 위해 현재 비밀번호를 입력해 주세요';
            els.deleteConfirmInput.type = 'password';
            els.deleteConfirmInput.placeholder = '현재 비밀번호 입력';
            els.deleteConfirmInput.setAttribute('autocomplete', 'current-password');
        } else {
            els.accountPwHeading.textContent = '이메일 로그인용 비밀번호 설정';
            els.accountPwHint.textContent = '비밀번호를 설정해 두면 Google 로그인과 이메일+비밀번호 로그인을 모두 사용할 수 있습니다.';
            els.currentPwWrap.style.display = 'none';
            els.deleteConfirmLabel.textContent = `본인 확인을 위해 가입 이메일(${u.email})을 그대로 입력해 주세요`;
            els.deleteConfirmInput.type = 'email';
            els.deleteConfirmInput.placeholder = u.email || '가입 이메일 주소 입력';
            els.deleteConfirmInput.setAttribute('autocomplete', 'off');
        }
    }

    function openAccountModal() {
        if (!state.currentUser) {
            openAuthModal();
            return;
        }
        setAccountAlert('');
        populateAccountModal();
        els.accountModal.classList.add('open');
    }

    function switchAuthTab(mode) {
        state.authMode = mode;
        const isReg = mode === 'register';
        els.tabLoginBtn.classList.toggle('active', !isReg);
        els.tabLoginBtn.setAttribute('aria-selected', String(!isReg));
        els.tabRegisterBtn.classList.toggle('active', isReg);
        els.tabRegisterBtn.setAttribute('aria-selected', String(isReg));
        els.nicknameFieldWrap.style.display = isReg ? 'flex' : 'none';
        els.authPasswordInput.setAttribute('autocomplete', isReg ? 'new-password' : 'current-password');
        els.authSubmitBtn.textContent = isReg ? '이메일로 회원가입' : '이메일로 로그인';
        setAuthAlert('');
    }

    async function completeLoginSession(data) {
        state.authToken = data.token;
        state.currentUser = data.user;
        localStorage.setItem(STORAGE_AUTH_TOKEN, data.token);
        renderAuthHeader();
        els.authModal.classList.remove('open');
        els.emailAuthForm.reset();
        setAuthAlert('');
        await loadPreferences();
        await refreshCurrentMainView();
    }

    async function handleLogout() {
        state.authToken = '';
        state.currentUser = null;
        localStorage.removeItem(STORAGE_AUTH_TOKEN);
        if (window.google && google.accounts && google.accounts.id) {
            google.accounts.id.disableAutoSelect();
        }
        renderAuthHeader();
        await loadPreferences();
        await refreshCurrentMainView();
    }

    async function handleGoogleCredentialResponse(response) {
        if (!response || !response.credential) return;
        setAuthAlert('Google 계정 인증 중...', 'success');
        try {
            const data = await apiFetch('/api/auth/google', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    credential: response.credential,
                    client_id: state.clientId,
                }),
            });
            await completeLoginSession(data);
        } catch (err) {
            setAuthAlert(err.message || 'Google 로그인 처리에 실패했습니다.', 'error');
        }
    }

    async function ensureAuthConfigAndGoogleBtn() {
        try {
            const cfg = await apiFetch('/api/auth/config');
            state.googleClientId = cfg.google_client_id || null;
        } catch (err) {
            state.googleClientId = null;
        }

        els.googleBtnContainer.innerHTML = '';
        if (!state.googleClientId) {
            els.googleStatusHint.textContent = 'Docker 서버 연결 후 Google 로그인 버튼이 활성화됩니다.';
            return;
        }
        if (!(window.google && google.accounts && google.accounts.id)) {
            els.googleStatusHint.textContent = 'Google 인증 스크립트를 불러오는 중입니다.';
            return;
        }

        if (state.googleInitializedFor !== state.googleClientId) {
            google.accounts.id.initialize({
                client_id: state.googleClientId,
                callback: handleGoogleCredentialResponse,
            });
            state.googleInitializedFor = state.googleClientId;
        }

        google.accounts.id.renderButton(els.googleBtnContainer, {
            theme: 'filled_black',
            size: 'large',
            text: 'continue_with',
            shape: 'rectangular',
            width: 350,
            locale: 'ko',
        });
        els.googleStatusHint.textContent = '';
    }

    async function openAuthModal() {
        switchAuthTab('login');
        els.authModal.classList.add('open');
        await ensureAuthConfigAndGoogleBtn();
        els.authEmailInput.focus();
    }

    async function restoreSession() {
        if (!state.authToken) {
            renderAuthHeader();
            return;
        }
        try {
            const data = await apiFetch('/api/auth/me');
            if (data && data.authenticated && data.user) {
                state.currentUser = data.user;
            } else {
                state.authToken = '';
                localStorage.removeItem(STORAGE_AUTH_TOKEN);
            }
        } catch (err) {
            if (err.status === 401) {
                state.authToken = '';
                state.currentUser = null;
                localStorage.removeItem(STORAGE_AUTH_TOKEN);
            }
        }
        renderAuthHeader();
    }

    // -------------------------
    // 메인 모드(맞춤 추천 · 상영관 개봉예정작 · 한국 OTT 인기) 전환
    // -------------------------

    async function loadOttProviders() {
        try {
            const list = await apiFetch('/api/ott/providers');
            state.ottProviders = list || [];
            state.ottMapById = {};
            state.ottProviders.forEach((p) => { state.ottMapById[p.id] = p; });
            renderOttStrip();
            renderTasteSummaryBanner();
        } catch (err) {
            state.ottProviders = [];
        }
    }

    function renderOttStrip() {
        const recBtn = `<button type="button" class="ott-tab ${state.activeView === 'recommend' ? 'active' : ''}" data-provider="recommend">내 취향 맞춤 추천</button>`;
        const upcomingBtn = `
            <button type="button" class="ott-tab upcoming-tab ${state.activeView === 'upcoming' ? 'active' : ''}" data-provider="upcoming">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                    <rect x="3" y="4" width="18" height="18" rx="2" ry="2"></rect>
                    <line x1="16" y1="2" x2="16" y2="6"></line>
                    <line x1="8" y1="2" x2="8" y2="6"></line>
                    <line x1="3" y1="10" x2="21" y2="10"></line>
                </svg>
                <span>상영관 개봉예정작</span>
            </button>
        `;
        const ottBtns = state.ottProviders.map((p) => {
            const isActive = String(state.activeView) === String(p.id);
            const fbLogo = p.logo_path ? `https://image.tmdb.org/t/p/w92${p.logo_path}` : '';
            const logoHtml = (p.logo_cache_url || fbLogo)
                ? `<img class="ott-logo-icon" ${mediaImgAttrs(p.logo_cache_url, fbLogo)} alt="">`
                : '';
            return `
                <button type="button" class="ott-tab ${isActive ? 'active' : ''}" data-provider="${p.id}">
                    ${logoHtml}
                    <span>${escapeHtml(p.name)} 인기</span>
                </button>
            `;
        }).join('');
        els.ottModeStrip.innerHTML = recBtn + upcomingBtn + ottBtns;
    }

    async function switchMainView(viewKey) {
        state.activeView = viewKey;
        renderOttStrip();
        const isRec = viewKey === 'recommend';
        const isUpcoming = viewKey === 'upcoming';
        els.recommendControlsWrap.style.display = isRec ? 'block' : 'none';
        els.upcomingControlsBar.classList.toggle('open', isUpcoming);
        els.ottExcludeWatchedWrap.style.display = isRec ? 'none' : 'inline-flex';
        await refreshCurrentMainView();
    }

    async function refreshCurrentMainView() {
        if (state.activeView === 'recommend') {
            await loadRecommendations();
        } else if (state.activeView === 'upcoming') {
            await loadUpcomingMovies();
        } else {
            await loadOttPopular(state.activeView);
        }
    }

    // -------------------------
    // 취향 · 장르 · 구독 OTT 설정 관리
    // -------------------------

    async function loadPreferences() {
        try {
            const p = await apiFetch('/api/preferences');
            state.prefs = Object.assign(state.prefs, p);
            els.yearFromInput.value = state.prefs.year_from || '';
            els.yearToInput.value = state.prefs.year_to || '';
            renderTasteSummaryBanner();
        } catch (err) {
            // 오프라인 시 기본값 유지
        }
    }

    function renderTasteSummaryBanner() {
        const p = state.prefs;
        const prefNames = (p.preferred_genres || []).map((id) => state.genreMap[id]).filter(Boolean);
        const exclNames = (p.excluded_genres || []).map((id) => state.genreMap[id]).filter(Boolean);
        const ottNames = (p.preferred_providers || []).map((id) => state.ottMapById[id]?.name).filter(Boolean);
        const langNames = (p.preferred_languages || []).map((c) => LANG_LABELS[c] || c);
        const modeLabel = TASTE_MODE_LABELS[p.taste_mode] || TASTE_MODE_LABELS.balanced;

        const activeCount = prefNames.length + exclNames.length + ottNames.length + langNames.length + (p.min_rating > 0 ? 1 : 0);
        els.prefCountBadge.textContent = activeCount > 0 ? `${activeCount}개 적용` : '기본';

        const pills = [`<span class="taste-pill">${escapeHtml(modeLabel)}</span>`];
        if (ottNames.length > 0) {
            pills.push(`<span class="taste-pill">구독 OTT: ${escapeHtml(ottNames.join(' · '))}</span>`);
        }
        if (prefNames.length > 0) {
            pills.push(`<span class="taste-pill">선호: ${escapeHtml(prefNames.join(' · '))}</span>`);
        }
        if (exclNames.length > 0) {
            pills.push(`<span class="taste-pill excl">제외: ${escapeHtml(exclNames.join(' · '))}</span>`);
        }
        if (langNames.length > 0) {
            pills.push(`<span class="taste-pill">국가: ${escapeHtml(langNames.join(' · '))}</span>`);
        }
        if (p.min_rating > 0) {
            pills.push(`<span class="taste-pill">최소 ★${Number(p.min_rating).toFixed(1)}</span>`);
        }
        if (prefNames.length === 0 && (p.learned_genres || []).length > 0) {
            const learned = p.learned_genres.map((g) => g.name).join(' · ');
            pills.push(`<span class="taste-pill">시청·찜 학습 취향: ${escapeHtml(learned)}</span>`);
        }

        els.tasteSummaryContent.innerHTML = `<strong>추천 취향 기준:</strong> ${pills.join('')}`;
    }

    function renderPrefModalControls() {
        const d = state.draftPrefs;

        els.prefOttChips.innerHTML = state.ottProviders.map((p) => {
            const active = d.preferred_providers.includes(p.id);
            const fbLogo = p.logo_path ? `https://image.tmdb.org/t/p/w92${p.logo_path}` : '';
            const logoHtml = (p.logo_cache_url || fbLogo)
                ? `<img style="width:16px;height:16px;border-radius:3px;" ${mediaImgAttrs(p.logo_cache_url, fbLogo)} alt="">`
                : '';
            return `<button type="button" class="chip ${active ? 'active' : ''}" data-pid="${p.id}">${logoHtml}<span>${escapeHtml(p.name)}</span></button>`;
        }).join('');

        els.prefGenreChips.innerHTML = state.genres.map((g) => {
            const active = d.preferred_genres.includes(g.id);
            return `<button type="button" class="chip ${active ? 'active' : ''}" data-gid="${g.id}">${escapeHtml(g.name)}</button>`;
        }).join('');

        els.exclGenreChips.innerHTML = state.genres.map((g) => {
            const active = d.excluded_genres.includes(g.id);
            return `<button type="button" class="chip ${active ? 'excluded-active' : ''}" data-gid="${g.id}">${escapeHtml(g.name)}</button>`;
        }).join('');

        els.tasteModeChips.querySelectorAll('.chip').forEach((btn) => {
            btn.classList.toggle('active', btn.dataset.mode === d.taste_mode);
        });

        els.prefLangChips.querySelectorAll('.chip').forEach((btn) => {
            btn.classList.toggle('active', d.preferred_languages.includes(btn.dataset.lang));
        });

        els.prefMinRatingSelect.value = String(d.min_rating || 0);
        els.prefYearFromInput.value = d.year_from || '';
        els.prefYearToInput.value = d.year_to || '';
        els.prefExcludeWishlistCheck.checked = d.exclude_wishlist !== false;

        if ((state.prefs.learned_genres || []).length > 0) {
            const names = state.prefs.learned_genres.map((g) => g.name).join(', ');
            els.learnedGenresNote.textContent = `시청 완료 및 보고 싶은 영화 분석 결과 주요 관심 장르: ${names}`;
        } else {
            els.learnedGenresNote.textContent = '시청 완료 또는 보고 싶은 영화를 추가하면 내 장르 성향도 추천 점수에 함께 반영됩니다.';
        }
    }

    async function openPrefModal() {
        await loadPreferences();
        state.draftPrefs = {
            preferred_genres: [...(state.prefs.preferred_genres || [])],
            excluded_genres: [...(state.prefs.excluded_genres || [])],
            preferred_providers: [...(state.prefs.preferred_providers || [])],
            taste_mode: state.prefs.taste_mode || 'balanced',
            min_rating: Number(state.prefs.min_rating || 0),
            preferred_languages: [...(state.prefs.preferred_languages || [])],
            year_from: state.prefs.year_from || '',
            year_to: state.prefs.year_to || '',
            exclude_wishlist: state.prefs.exclude_wishlist !== false,
        };
        renderPrefModalControls();
        els.prefModal.classList.add('open');
    }

    async function savePrefModal() {
        const d = state.draftPrefs;
        d.min_rating = Number(els.prefMinRatingSelect.value || 0);
        d.year_from = els.prefYearFromInput.value.trim() || null;
        d.year_to = els.prefYearToInput.value.trim() || null;
        d.exclude_wishlist = els.prefExcludeWishlistCheck.checked;

        els.savePrefBtn.disabled = true;
        try {
            const saved = await apiFetch('/api/preferences', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(d),
            });
            state.prefs = Object.assign(state.prefs, saved);
            els.genreSelect.value = 'all';
            els.yearFromInput.value = state.prefs.year_from || '';
            els.yearToInput.value = state.prefs.year_to || '';
            renderTasteSummaryBanner();
            els.prefModal.classList.remove('open');
            await switchMainView('recommend');
        } catch (err) {
            alert('취향 설정 저장 중 서버 통신 오류가 발생했습니다.');
        } finally {
            els.savePrefBtn.disabled = false;
        }
    }

    // -------------------------
    // 헬스체크 · API 절감률 · 카드 렌더링
    // -------------------------

    async function checkHealth() {
        try {
            const data = await apiFetch('/api/health');
            els.serverToggleBtn.classList.remove('offline');
            els.serverToggleBtn.classList.add('online');
            const dc = data.datacenter || {};
            const usage = dc.api_usage || {};
            const bySvc = usage.by_service || {};
            const ms = dc.media_storage || {};
            const savingsPct = usage.savings_rate_pct || 0;

            els.serverStatusText.textContent = `Docker 연결됨 · API 캐시 절감 ${savingsPct}%`;
            els.cacheMetricsGrid.innerHTML = `
                <div class="metric-box">
                    <div class="metric-label">전체 API · 이미지 캐시 절감률</div>
                    <div class="metric-value emerald">${savingsPct}% (히트 ${usage.total_cache_hits || 0}회)</div>
                </div>
                <div class="metric-box">
                    <div class="metric-label">PostgreSQL 17 적재 현황</div>
                    <div class="metric-value">영화 ${dc.movies_count || 0} · 상영관 ${dc.kr_theatrical_cached || 0}건</div>
                </div>
                <div class="metric-box">
                    <div class="metric-label">로컬 볼륨 저장 썸네일</div>
                    <div class="metric-value">${ms.files_count || 0}장 (${ms.total_mb || 0} MB)</div>
                </div>
                <div class="metric-box">
                    <div class="metric-label">TMDB 캐시 히트 / 실호출</div>
                    <div class="metric-value">${bySvc.tmdb?.cache_hits || 0}회 / ${bySvc.tmdb?.api_calls || 0}회</div>
                </div>
                <div class="metric-box">
                    <div class="metric-label">YouTube 캐시 히트 / 실호출</div>
                    <div class="metric-value">${bySvc.youtube?.cache_hits || 0}회 / ${bySvc.youtube?.api_calls || 0}회</div>
                </div>
                <div class="metric-box">
                    <div class="metric-label">예고편 · OST · OTT 매핑</div>
                    <div class="metric-value">예고편 ${dc.cached_trailers || 0} · OST ${dc.cached_osts || 0} · OTT ${dc.ott_movie_links || 0}</div>
                </div>
            `;
            return true;
        } catch (err) {
            els.serverToggleBtn.classList.remove('online');
            els.serverToggleBtn.classList.add('offline');
            els.serverStatusText.textContent = 'Docker 서버 연결 필요 (클릭하여 주소 설정)';
            return false;
        }
    }

    async function loadGenres() {
        try {
            const genres = await apiFetch('/api/genres');
            state.genres = genres || [];
            state.genreMap = {};
            state.genres.forEach((g) => { state.genreMap[g.id] = g.name; });

            const current = els.genreSelect.value;
            const upCurrent = els.upcomingGenreSelect.value;
            els.genreSelect.innerHTML = '<option value="all">내 취향 설정 기준 (전체)</option>';
            els.upcomingGenreSelect.innerHTML = '<option value="all">전체 장르 개봉예정작</option>';

            state.genres.forEach((g) => {
                const opt1 = document.createElement('option');
                opt1.value = g.id;
                opt1.textContent = g.name;
                els.genreSelect.appendChild(opt1);

                const opt2 = document.createElement('option');
                opt2.value = g.id;
                opt2.textContent = g.name;
                els.upcomingGenreSelect.appendChild(opt2);
            });
            if (current) els.genreSelect.value = current;
            if (upCurrent) els.upcomingGenreSelect.value = upCurrent;
            renderTasteSummaryBanner();
        } catch (err) {
            state.genres = [];
        }
    }

    function buildPosterHtml(movie) {
        if (movie.poster_path) {
            const fb = `https://image.tmdb.org/t/p/w500${movie.poster_path}`;
            return `<img ${mediaImgAttrs(movie.poster_cache_url, fb)} alt="${escapeHtml(movie.title)} 포스터" loading="lazy">`;
        }
        return `<div style="height:100%;display:flex;align-items:center;justify-content:center;color:#64748b;font-size:0.85rem;">포스터 없음</div>`;
    }

    function buildTheatricalBoxHtml(movie) {
        if (!movie.kr_theatrical_date) return '';
        const isUpcomingOrToday = movie.days_until_release !== null && movie.days_until_release >= 0;
        const dateLabel = isUpcomingOrToday
            ? `상영관 개봉예정일: ${movie.kr_theatrical_date}`
            : `한국 상영관 개봉일: ${movie.kr_theatrical_date}`;
        const certHtml = movie.certification_label
            ? `<span class="cert-pill">${escapeHtml(movie.certification_label)}</span>`
            : '';
        const subType = movie.kr_release_note || movie.kr_release_type_label || '상영관 개봉';
        const bookingHtml = movie.theater_booking_url
            ? `<a class="booking-link" href="${escapeHtml(movie.theater_booking_url)}" target="_blank" rel="noopener noreferrer">상영시간표 · 예매</a>`
            : '';

        return `
            <div class="theatrical-box">
                <div class="theatrical-top">
                    <span class="theatrical-date">${escapeHtml(dateLabel)}</span>
                    ${certHtml}
                </div>
                <div class="theatrical-bottom">
                    <span>${escapeHtml(subType)}</span>
                    ${bookingHtml}
                </div>
            </div>
        `;
    }

    function renderMovies(movies) {
        if (!movies || movies.length === 0) {
            els.movieContainer.innerHTML = `
                <div class="state-box">
                    <h3>조건에 일치하는 영화가 없습니다</h3>
                    <p>필터 조건을 완화하거나 다른 탭을 선택해 보세요.</p>
                </div>
            `;
            return;
        }

        const cardsHtml = movies.map((movie, idx) => {
            const rating = movie.vote_average && Number(movie.vote_average) > 0
                ? Number(movie.vote_average).toFixed(1)
                : '개봉전';
            const relDate = movie.kr_theatrical_date || movie.release_date || '개봉일 미상';
            const genresHtml = (movie.genre_names || []).slice(0, 3)
                .map((name) => `<span class="genre-tag">${escapeHtml(name)}</span>`)
                .join('');

            const reasonsHtml = (movie.match_reasons || []).map((r) => {
                const isDday = r.includes('D-') || r.includes('D-Day') || r.includes('상영중');
                return `<span class="match-chip ${isDday ? 'dday' : ''}">${escapeHtml(r)}</span>`;
            }).join('');

            const theatricalBoxHtml = buildTheatricalBoxHtml(movie);

            const ottBadgesHtml = (movie.ott_providers || []).slice(0, 4).map((o) => {
                const fbLogo = o.logo_path ? `https://image.tmdb.org/t/p/w92${o.logo_path}` : '';
                const imgTag = (o.logo_cache_url || fbLogo)
                    ? `<img ${mediaImgAttrs(o.logo_cache_url, fbLogo)} alt="">`
                    : '';
                return `<span class="ott-mini-badge">${imgTag}${escapeHtml(o.name)}</span>`;
            }).join('');

            const trailerHtml = movie.youtube_id
                ? `
                    <button type="button" class="media-item js-play-video"
                        data-vid="${escapeHtml(movie.youtube_id)}"
                        data-title="${escapeHtml(movie.youtube_title || (movie.title + ' 공식 예고편'))}">
                        <img class="media-thumb" ${mediaImgAttrs(movie.youtube_thumb_cache_url, movie.youtube_thumbnail)} alt="" loading="lazy">
                        <span class="media-info">
                            <span class="media-kind">공식 예고편 / 티저</span>
                            <span class="media-title">${escapeHtml(movie.youtube_title)}</span>
                        </span>
                    </button>
                `
                : `<div class="media-empty"><span>등록된 공식 예고편 없음</span></div>`;

            const ostHtml = movie.ost_youtube_id
                ? `
                    <button type="button" class="media-item js-play-video"
                        data-vid="${escapeHtml(movie.ost_youtube_id)}"
                        data-title="${escapeHtml(movie.ost_youtube_title || (movie.title + ' 공식 OST'))}">
                        <img class="media-thumb" ${mediaImgAttrs(movie.ost_thumb_cache_url, movie.ost_youtube_thumbnail)} alt="" loading="lazy">
                        <span class="media-info">
                            <span class="media-kind ost">공식 OST</span>
                            <span class="media-title">${escapeHtml(movie.ost_youtube_title)}</span>
                        </span>
                    </button>
                `
                : `
                    <div class="media-empty" id="ost-slot-${movie.id}">
                        <span>공식 OST 미조회</span>
                        <button type="button" class="btn-mini js-load-ost"
                            data-id="${movie.id}"
                            data-title="${escapeHtml(movie.title)}">OST 찾기</button>
                    </div>
                `;

            const wishSaved = Boolean(movie.is_wishlisted);
            const wishBtnLabel = wishSaved ? '담김 (보고싶은)' : '보고 싶은 영화';
            const isWatched = Boolean(movie.is_watched);

            return `
                <article class="movie-card" data-movie-id="${movie.id}">
                    <div class="poster-wrap">
                        ${buildPosterHtml(movie)}
                        <span class="rank-badge">#${idx + 1}</span>
                        <span class="rating-badge" aria-label="평점 ${rating}">★ ${rating}</span>
                        ${reasonsHtml ? `<div class="match-badges">${reasonsHtml}</div>` : ''}
                    </div>
                    <div class="card-body">
                        <h2 class="movie-title">${escapeHtml(movie.title)}</h2>
                        <div class="movie-submeta">
                            <span>${escapeHtml(relDate)}</span>
                            ${genresHtml}
                        </div>
                        ${theatricalBoxHtml}
                        ${ottBadgesHtml ? `<div class="card-ott-row">${ottBadgesHtml}</div>` : ''}
                        <p class="movie-overview">${escapeHtml(movie.overview || '줄거리 정보가 제공되지 않은 작품입니다.')}</p>
                        <div class="media-section">
                            ${trailerHtml}
                            ${ostHtml}
                        </div>
                        <div class="card-actions-grid">
                            <button type="button" class="btn-card-action wishlist ${wishSaved ? 'saved' : ''} js-toggle-wishlist"
                                data-id="${movie.id}"
                                data-saved="${wishSaved ? '1' : '0'}"
                                data-title="${escapeHtml(movie.title)}"
                                data-poster="${escapeHtml(movie.poster_path || '')}"
                                data-release="${escapeHtml(relDate)}"
                                data-rating="${movie.vote_average || 0}">
                                <svg width="15" height="15" viewBox="0 0 24 24" fill="${wishSaved ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                    <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"></path>
                                </svg>
                                ${wishBtnLabel}
                            </button>
                            <button type="button" class="btn-card-action watched ${isWatched ? 'done' : ''} js-mark-watched"
                                data-id="${movie.id}"
                                data-watched="${isWatched ? '1' : '0'}"
                                data-title="${escapeHtml(movie.title)}"
                                data-poster="${escapeHtml(movie.poster_path || '')}">
                                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                                    <polyline points="20 6 9 17 4 12"></polyline>
                                </svg>
                                ${isWatched ? '시청 완료됨' : '시청 완료'}
                            </button>
                        </div>
                    </div>
                </article>
            `;
        }).join('');

        els.movieContainer.innerHTML = `<div class="movie-grid">${cardsHtml}</div>`;
    }

    async function loadRecommendations() {
        els.resultsSummary.textContent = 'Docker 로컬 캐시 및 맞춤 추천 목록을 조회하는 중...';
        const params = new URLSearchParams({
            genre_id: els.genreSelect.value || 'all',
            include_ost: els.includeOstToggle.checked ? 'true' : 'false',
            client_id: state.clientId,
            limit: '10',
            year_from: els.yearFromInput.value.trim(),
            year_to: els.yearToInput.value.trim(),
        });

        try {
            const data = await apiFetch(`/api/recommendations?${params.toString()}`);
            state.movies = data.movies || [];
            els.watchedCountBadge.textContent = data.watched_count || 0;
            els.wishlistCountBadge.textContent = data.wishlist_count || 0;
            if (data.preferences) {
                state.prefs = Object.assign(state.prefs, data.preferences);
                renderTasteSummaryBanner();
            }

            const accountLabel = state.currentUser
                ? ` · [${state.currentUser.display_name} 계정 동기화]`
                : ' · [비로그인 브라우저 기준]';
            els.resultsSummary.textContent = `맞춤 추천 영화 ${state.movies.length}편 (보고 싶은 영화: ${data.wishlist_count || 0}편 · 시청 완료: ${data.watched_count || 0}편)${accountLabel}`;
            renderMovies(state.movies);
            checkHealth();
        } catch (err) {
            els.serverPanel.classList.add('open');
            els.resultsSummary.textContent = 'Docker 백엔드 서버 연결 실패';
            els.movieContainer.innerHTML = `
                <div class="state-box">
                    <h3>Docker 백엔드 서버에 연결할 수 없습니다</h3>
                    <p style="margin-bottom:10px;">현재 설정된 API 서버 주소: <code>${escapeHtml(state.apiBase)}</code></p>
                    <p>개발컴 Docker 실행 상태를 확인하거나 상단에 Cloudflare 터널 주소(<code>https://*.trycloudflare.com</code>)를 입력해 주세요.</p>
                </div>
            `;
            checkHealth();
        }
    }

    async function loadUpcomingMovies() {
        els.resultsSummary.textContent = '대한민국 상영관 개봉예정작 및 극장 개봉일정을 불러오는 중...';
        const params = new URLSearchParams({
            sort: state.upcomingSort,
            genre_id: els.upcomingGenreSelect.value || 'all',
            exclude_watched: els.ottExcludeWatchedCheck.checked ? 'true' : 'false',
            include_ost: els.includeOstToggle.checked ? 'true' : 'false',
            limit: '12',
        });

        try {
            const data = await apiFetch(`/api/upcoming?${params.toString()}`);
            state.movies = data.movies || [];
            els.watchedCountBadge.textContent = data.watched_count || 0;
            els.wishlistCountBadge.textContent = data.wishlist_count || 0;
            const sortLabel = state.upcomingSort === 'date' ? '개봉일 임박순 (D-Day)' : '기대작 인기순';
            els.resultsSummary.textContent = `대한민국 상영관 개봉예정작 ${state.movies.length}편 (${sortLabel} · 기준일 ${data.today})`;
            renderMovies(state.movies);
            checkHealth();
        } catch (err) {
            els.resultsSummary.textContent = '상영관 개봉예정작 조회 실패';
        }
    }

    async function loadOttPopular(providerId) {
        const ottName = state.ottMapById[providerId]?.name || 'OTT';
        els.resultsSummary.textContent = `${ottName} 한국 실시간 인기 목록을 로컬 캐시에서 불러오는 중...`;
        const params = new URLSearchParams({
            provider_id: String(providerId),
            exclude_watched: els.ottExcludeWatchedCheck.checked ? 'true' : 'false',
            include_ost: els.includeOstToggle.checked ? 'true' : 'false',
            limit: '10',
        });
        try {
            const data = await apiFetch(`/api/ott/popular?${params.toString()}`);
            state.movies = data.movies || [];
            els.watchedCountBadge.textContent = data.watched_count || 0;
            els.wishlistCountBadge.textContent = data.wishlist_count || 0;
            const modeNote = els.ottExcludeWatchedCheck.checked ? '미시청 인기작' : '전체 인기 순위';
            els.resultsSummary.textContent = `${data.provider_name} 지금 인기 있는 영화 ${state.movies.length}편 (${modeNote} · DB 캐시 서빙)`;
            renderMovies(state.movies);
            checkHealth();
        } catch (err) {
            els.resultsSummary.textContent = `${ottName} 인기 목록 조회 실패`;
        }
    }

    async function markMovieWatched(btn) {
        const movieId = Number(btn.dataset.id);
        const alreadyWatched = btn.dataset.watched === '1';
        try {
            if (alreadyWatched) {
                await apiFetch(`/api/watched/${movieId}`, { method: 'DELETE' });
            } else {
                await apiFetch('/api/watched', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        client_id: state.clientId,
                        movie_id: movieId,
                        title: btn.dataset.title,
                        poster_path: btn.dataset.poster || null,
                    }),
                });
            }
            await loadPreferences();
            await refreshCurrentMainView();
        } catch (err) {
            alert('시청 완료 처리 중 오류가 발생했습니다.');
        }
    }

    async function toggleWishlistFromCard(btn) {
        const movieId = Number(btn.dataset.id);
        const isSaved = btn.dataset.saved === '1';
        try {
            if (isSaved) {
                await apiFetch(`/api/wishlist/${movieId}`, { method: 'DELETE' });
            } else {
                await apiFetch('/api/wishlist', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        movie_id: movieId,
                        title: btn.dataset.title,
                        poster_path: btn.dataset.poster || null,
                        release_date: btn.dataset.release || '',
                        vote_average: Number(btn.dataset.rating || 0),
                    }),
                });
            }
            await loadPreferences();
            await refreshCurrentMainView();
        } catch (err) {
            alert('보고 싶은 영화 처리 중 오류가 발생했습니다.');
        }
    }

    async function loadSingleOst(movieId, title, slotEl) {
        slotEl.innerHTML = '<span>공식 OST 검색 중...</span>';
        try {
            const params = new URLSearchParams({ title: title });
            const data = await apiFetch(`/api/movies/${movieId}/ost?${params.toString()}`);
            if (data.found && data.ost) {
                slotEl.outerHTML = `
                    <button type="button" class="media-item js-play-video"
                        data-vid="${escapeHtml(data.ost.id)}"
                        data-title="${escapeHtml(data.ost.title)}">
                        <img class="media-thumb" ${mediaImgAttrs(data.ost.thumb_cache_url, data.ost.thumbnail)} alt="" loading="lazy">
                        <span class="media-info">
                            <span class="media-kind ost">공식 OST</span>
                            <span class="media-title">${escapeHtml(data.ost.title)}</span>
                        </span>
                    </button>
                `;
                checkHealth();
            } else if (data.reason === 'missing_youtube_key' || data.reason === 'youtube_quota_exceeded') {
                const q = encodeURIComponent(title + ' Official OST');
                slotEl.innerHTML = `<span>YouTube 직접 확인</span><a class="btn-mini" style="text-decoration:none;" href="https://www.youtube.com/results?search_query=${q}" target="_blank" rel="noopener noreferrer">YouTube 검색</a>`;
            } else {
                slotEl.innerHTML = '<span>공식 채널 OST 결과 없음</span>';
            }
        } catch (err) {
            slotEl.innerHTML = '<span>OST 조회 실패</span>';
        }
    }

    // -------------------------
    // 시청 완료 검색·선택 추가 및 목록 관리
    // -------------------------

    function switchWatchedTab(tab) {
        const isSearch = tab === 'search';
        els.watchedTabSearchBtn.classList.toggle('active', isSearch);
        els.watchedTabSearchBtn.setAttribute('aria-selected', String(isSearch));
        els.watchedTabListBtn.classList.toggle('active', !isSearch);
        els.watchedTabListBtn.setAttribute('aria-selected', String(!isSearch));
        els.watchedSearchPane.style.display = isSearch ? 'block' : 'none';
        els.watchedListPane.style.display = isSearch ? 'none' : 'block';
        if (!isSearch) loadWatchedListRows();
    }

    function updateWatchedBatchBar() {
        const cnt = state.watchedSelectedMap.size;
        els.watchedBatchBar.style.display = cnt > 0 ? 'flex' : 'none';
        els.watchedSelectedCountText.textContent = `${cnt}편 선택됨`;
    }

    function renderWatchedSearchResults() {
        const items = state.watchedSearchCache;
        if (!items || items.length === 0) {
            els.watchedSearchResults.innerHTML = '<p style="color:var(--text-secondary);text-align:center;padding:24px 0;">검색 결과가 없습니다.</p>';
            return;
        }
        els.watchedSearchResults.innerHTML = items.map((m) => {
            const checked = state.watchedSelectedMap.has(m.id);
            const fb = m.poster_path ? `https://image.tmdb.org/t/p/w200${m.poster_path}` : '';
            const poster = m.poster_path ? `<img class="row-poster" ${mediaImgAttrs(m.poster_small_cache_url, fb)} alt="">` : `<div class="row-poster"></div>`;
            const sub = [m.release_date ? m.release_date.slice(0, 4) : '', (m.genre_names || []).slice(0, 3).join(', '), m.vote_average ? `★ ${Number(m.vote_average).toFixed(1)}` : ''].filter(Boolean).join(' · ');
            return `
                <div class="movie-row-item">
                    ${m.is_watched ? '' : `<input type="checkbox" class="js-watched-check" data-id="${m.id}" ${checked ? 'checked' : ''} aria-label="${escapeHtml(m.title)} 선택">`}
                    ${poster}
                    <div class="row-info">
                        <div class="row-title">${escapeHtml(m.title)}</div>
                        <div class="row-sub">${escapeHtml(sub)}</div>
                    </div>
                    <div class="row-actions">
                        ${m.is_watched
                            ? `<span class="tag-status">시청 완료됨</span>`
                            : `<button type="button" class="btn-mini js-watched-quick-add" data-id="${m.id}">바로 추가</button>`}
                    </div>
                </div>
            `;
        }).join('');
        updateWatchedBatchBar();
    }

    async function executeWatchedSearch(q) {
        if (!q) return;
        els.watchedSearchResults.innerHTML = '<p style="color:var(--text-secondary);padding:16px 0;">영화를 검색하는 중...</p>';
        try {
            const data = await apiFetch(`/api/movies/search?q=${encodeURIComponent(q)}`);
            state.watchedSearchCache = data.results || [];
            renderWatchedSearchResults();
            checkHealth();
        } catch (err) {
            els.watchedSearchResults.innerHTML = '<p style="color:#fda4af;">영화 검색에 실패했습니다.</p>';
        }
    }

    async function loadWatchedListRows() {
        els.watchedModalBody.innerHTML = '<p style="color:var(--text-secondary);">목록을 불러오는 중...</p>';
        try {
            const data = await apiFetch('/api/watched');
            const items = data.items || [];
            els.watchedCountBadge.textContent = items.length;
            if (items.length === 0) {
                els.watchedModalBody.innerHTML = '<p style="color:var(--text-secondary);text-align:center;padding:24px 0;">아직 시청 완료로 등록한 영화가 없습니다.</p>';
                return;
            }
            els.watchedModalBody.innerHTML = items.map((item) => {
                const fb = item.poster_path ? `https://image.tmdb.org/t/p/w200${item.poster_path}` : '';
                const poster = item.poster_path ? `<img class="row-poster" ${mediaImgAttrs(item.poster_small_cache_url, fb)} alt="">` : `<div class="row-poster"></div>`;
                return `
                    <div class="movie-row-item">
                        ${poster}
                        <div class="row-info">
                            <div class="row-title">${escapeHtml(item.movie_title || ('영화 #' + item.movie_id))}</div>
                            <div class="row-sub">${escapeHtml(item.release_date || '')}</div>
                        </div>
                        <div class="row-actions">
                            <button type="button" class="btn-mini js-restore-watched" data-id="${item.movie_id}">시청 완료 해제</button>
                        </div>
                    </div>
                `;
            }).join('');
        } catch (err) {
            els.watchedModalBody.innerHTML = '<p style="color:#fda4af;">목록을 불러오지 못했습니다.</p>';
        }
    }

    function openWatchedModal(defaultTab = 'search') {
        els.watchedModal.classList.add('open');
        switchWatchedTab(defaultTab);
        if (defaultTab === 'search') els.watchedSearchInput.focus();
    }

    // -------------------------
    // 보고 싶은 영화 (Watchlist) 관리
    // -------------------------

    function switchWishTab(tab) {
        const isList = tab === 'list';
        els.wishTabListBtn.classList.toggle('active', isList);
        els.wishTabListBtn.setAttribute('aria-selected', String(isList));
        els.wishTabSearchBtn.classList.toggle('active', !isList);
        els.wishTabSearchBtn.setAttribute('aria-selected', String(!isList));
        els.wishListPane.style.display = isList ? 'block' : 'none';
        els.wishSearchPane.style.display = isList ? 'none' : 'block';
        if (isList) loadWishlistRows();
    }

    async function loadWishlistRows() {
        els.wishlistModalBody.innerHTML = '<p style="color:var(--text-secondary);">목록을 불러오는 중...</p>';
        try {
            const data = await apiFetch('/api/wishlist');
            const items = data.items || [];
            els.wishlistCountBadge.textContent = items.length;
            if (items.length === 0) {
                els.wishlistModalBody.innerHTML = '<p style="color:var(--text-secondary);text-align:center;padding:24px 0;">보고 싶은 영화 목록이 비어 있습니다.</p>';
                return;
            }
            els.wishlistModalBody.innerHTML = items.map((item) => {
                const fb = item.poster_path ? `https://image.tmdb.org/t/p/w200${item.poster_path}` : '';
                const poster = item.poster_path ? `<img class="row-poster" ${mediaImgAttrs(item.poster_small_cache_url, fb)} alt="">` : `<div class="row-poster"></div>`;
                const rating = item.vote_average ? `★ ${Number(item.vote_average).toFixed(1)}` : '';
                const sub = [item.release_date || '', rating].filter(Boolean).join(' · ');
                const trailerBtn = item.youtube_id
                    ? `<button type="button" class="btn-mini js-play-video" data-vid="${escapeHtml(item.youtube_id)}" data-title="${escapeHtml(item.youtube_title || item.movie_title)}">예고편</button>`
                    : '';
                return `
                    <div class="movie-row-item">
                        ${poster}
                        <div class="row-info">
                            <div class="row-title">${escapeHtml(item.movie_title || ('영화 #' + item.movie_id))}</div>
                            <div class="row-sub">${escapeHtml(sub)}</div>
                        </div>
                        <div class="row-actions">
                            ${trailerBtn}
                            <button type="button" class="btn-mini js-complete-wish" data-id="${item.movie_id}">시청 완료로 이동</button>
                            <button type="button" class="btn-mini js-remove-wish" data-id="${item.movie_id}">삭제</button>
                        </div>
                    </div>
                `;
            }).join('');
        } catch (err) {
            els.wishlistModalBody.innerHTML = '<p style="color:#fda4af;">보고 싶은 영화 목록을 불러오지 못했습니다.</p>';
        }
    }

    function updateWishBatchBar() {
        const cnt = state.wishSelectedMap.size;
        els.wishBatchBar.style.display = cnt > 0 ? 'flex' : 'none';
        els.wishSelectedCountText.textContent = `${cnt}편 선택됨`;
    }

    function renderWishSearchResults() {
        const items = state.wishSearchCache;
        if (!items || items.length === 0) {
            els.wishSearchResults.innerHTML = '<p style="color:var(--text-secondary);text-align:center;padding:24px 0;">검색 결과가 없습니다.</p>';
            return;
        }
        els.wishSearchResults.innerHTML = items.map((m) => {
            const checked = state.wishSelectedMap.has(m.id);
            const disabled = m.is_wishlisted || m.is_watched;
            const fb = m.poster_path ? `https://image.tmdb.org/t/p/w200${m.poster_path}` : '';
            const poster = m.poster_path ? `<img class="row-poster" ${mediaImgAttrs(m.poster_small_cache_url, fb)} alt="">` : `<div class="row-poster"></div>`;
            const sub = [m.release_date ? m.release_date.slice(0, 4) : '', (m.genre_names || []).slice(0, 3).join(', '), m.vote_average ? `★ ${Number(m.vote_average).toFixed(1)}` : ''].filter(Boolean).join(' · ');
            let actionHtml = `<button type="button" class="btn-mini js-wish-quick-add" data-id="${m.id}">담기</button>`;
            if (m.is_watched) actionHtml = `<span class="tag-status">이미 시청 완료</span>`;
            else if (m.is_wishlisted) actionHtml = `<span class="tag-status">목록에 담김</span>`;

            return `
                <div class="movie-row-item">
                    ${disabled ? '' : `<input type="checkbox" class="js-wish-check" data-id="${m.id}" ${checked ? 'checked' : ''} aria-label="${escapeHtml(m.title)} 선택">`}
                    ${poster}
                    <div class="row-info">
                        <div class="row-title">${escapeHtml(m.title)}</div>
                        <div class="row-sub">${escapeHtml(sub)}</div>
                    </div>
                    <div class="row-actions">${actionHtml}</div>
                </div>
            `;
        }).join('');
        updateWishBatchBar();
    }

    async function executeWishSearch(q) {
        if (!q) return;
        els.wishSearchResults.innerHTML = '<p style="color:var(--text-secondary);padding:16px 0;">영화를 검색하는 중...</p>';
        try {
            const data = await apiFetch(`/api/movies/search?q=${encodeURIComponent(q)}`);
            state.wishSearchCache = data.results || [];
            renderWishSearchResults();
            checkHealth();
        } catch (err) {
            els.wishSearchResults.innerHTML = '<p style="color:#fda4af;">영화 검색에 실패했습니다.</p>';
        }
    }

    function openWishlistModal() {
        els.wishlistModal.classList.add('open');
        switchWishTab('list');
    }

    function openVideoModal(videoId, title) {
        els.videoModalTitle.textContent = title || '영상 재생';
        els.videoExternalLink.href = `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`;
        els.videoIframe.src = `https://www.youtube-nocookie.com/embed/${encodeURIComponent(videoId)}?autoplay=1&rel=0`;
        els.videoModal.classList.add('open');
    }

    function closeVideoModal() {
        els.videoModal.classList.remove('open');
        els.videoIframe.src = '';
    }

    // -------------------------
    // 이벤트 바인딩
    // -------------------------

    els.serverToggleBtn.addEventListener('click', () => {
        const isOpen = els.serverPanel.classList.toggle('open');
        els.serverToggleBtn.setAttribute('aria-expanded', String(isOpen));
    });

    els.saveApiBtn.addEventListener('click', async () => {
        const val = els.apiBaseInput.value.trim().replace(/\/+$/, '');
        if (!val) return;
        state.apiBase = val;
        localStorage.setItem(STORAGE_API_KEY, val);
        await restoreSession();
        await loadGenres();
        await loadOttProviders();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    els.resetApiBtn.addEventListener('click', async () => {
        const def = (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1')
            ? window.location.origin
            : 'http://localhost:5000';
        state.apiBase = def;
        els.apiBaseInput.value = def;
        localStorage.removeItem(STORAGE_API_KEY);
        await restoreSession();
        await loadGenres();
        await loadOttProviders();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    els.copyShareUrlBtn.addEventListener('click', async () => {
        const shareUrl = `${window.location.origin}${window.location.pathname}?api=${encodeURIComponent(state.apiBase)}`;
        try {
            await navigator.clipboard.writeText(shareUrl);
            els.copyShareUrlBtn.textContent = '복사 완료';
            setTimeout(() => { els.copyShareUrlBtn.textContent = '공유 링크 복사'; }, 1800);
        } catch (e) {
            prompt('아래 공유 링크를 복사하세요:', shareUrl);
        }
    });

    // 상단 모드 & 개봉예정작 정렬 이벤트
    els.ottModeStrip.addEventListener('click', (e) => {
        const tab = e.target.closest('.ott-tab');
        if (!tab) return;
        switchMainView(tab.dataset.provider);
    });

    els.upSortDateBtn.addEventListener('click', () => {
        state.upcomingSort = 'date';
        els.upSortDateBtn.classList.add('active');
        els.upSortPopBtn.classList.remove('active');
        loadUpcomingMovies();
    });

    els.upSortPopBtn.addEventListener('click', () => {
        state.upcomingSort = 'popularity';
        els.upSortPopBtn.classList.add('active');
        els.upSortDateBtn.classList.remove('active');
        loadUpcomingMovies();
    });

    els.upcomingGenreSelect.addEventListener('change', loadUpcomingMovies);

    els.ottExcludeWatchedCheck.addEventListener('change', () => {
        if (state.activeView !== 'recommend') {
            refreshCurrentMainView();
        }
    });

    // 취향 모달 이벤트
    els.openPrefModalBtn.addEventListener('click', openPrefModal);
    els.bannerOpenPrefBtn.addEventListener('click', openPrefModal);
    els.closePrefModalBtn.addEventListener('click', () => els.prefModal.classList.remove('open'));

    els.prefOttChips.addEventListener('click', (e) => {
        const btn = e.target.closest('.chip');
        if (!btn) return;
        const pid = Number(btn.dataset.pid);
        const arr = state.draftPrefs.preferred_providers;
        if (arr.includes(pid)) {
            state.draftPrefs.preferred_providers = arr.filter((x) => x !== pid);
        } else {
            state.draftPrefs.preferred_providers.push(pid);
        }
        renderPrefModalControls();
    });

    els.prefGenreChips.addEventListener('click', (e) => {
        const btn = e.target.closest('.chip');
        if (!btn) return;
        const gid = Number(btn.dataset.gid);
        const d = state.draftPrefs;
        if (d.preferred_genres.includes(gid)) {
            d.preferred_genres = d.preferred_genres.filter((x) => x !== gid);
        } else {
            d.preferred_genres.push(gid);
            d.excluded_genres = d.excluded_genres.filter((x) => x !== gid);
        }
        renderPrefModalControls();
    });

    els.exclGenreChips.addEventListener('click', (e) => {
        const btn = e.target.closest('.chip');
        if (!btn) return;
        const gid = Number(btn.dataset.gid);
        const d = state.draftPrefs;
        if (d.excluded_genres.includes(gid)) {
            d.excluded_genres = d.excluded_genres.filter((x) => x !== gid);
        } else {
            d.excluded_genres.push(gid);
            d.preferred_genres = d.preferred_genres.filter((x) => x !== gid);
        }
        renderPrefModalControls();
    });

    els.tasteModeChips.addEventListener('click', (e) => {
        const btn = e.target.closest('.chip');
        if (!btn) return;
        state.draftPrefs.taste_mode = btn.dataset.mode;
        renderPrefModalControls();
    });

    els.prefLangChips.addEventListener('click', (e) => {
        const btn = e.target.closest('.chip');
        if (!btn) return;
        const lang = btn.dataset.lang;
        const arr = state.draftPrefs.preferred_languages;
        if (arr.includes(lang)) {
            state.draftPrefs.preferred_languages = arr.filter((x) => x !== lang);
        } else {
            state.draftPrefs.preferred_languages.push(lang);
        }
        renderPrefModalControls();
    });

    els.resetPrefBtn.addEventListener('click', () => {
        state.draftPrefs = {
            preferred_genres: [],
            excluded_genres: [],
            preferred_providers: [],
            taste_mode: 'balanced',
            min_rating: 0,
            preferred_languages: [],
            year_from: '',
            year_to: '',
            exclude_wishlist: true,
        };
        renderPrefModalControls();
    });

    els.savePrefBtn.addEventListener('click', savePrefModal);

    // 시청 완료 모달 이벤트
    els.watchedModalBtn.addEventListener('click', () => openWatchedModal('search'));
    els.closeWatchedModalBtn.addEventListener('click', () => els.watchedModal.classList.remove('open'));
    els.watchedTabSearchBtn.addEventListener('click', () => switchWatchedTab('search'));
    els.watchedTabListBtn.addEventListener('click', () => switchWatchedTab('list'));

    els.watchedSearchForm.addEventListener('submit', (e) => {
        e.preventDefault();
        state.watchedSelectedMap.clear();
        executeWatchedSearch(els.watchedSearchInput.value.trim());
    });

    els.watchedSearchResults.addEventListener('change', (e) => {
        const chk = e.target.closest('.js-watched-check');
        if (!chk) return;
        const mid = Number(chk.dataset.id);
        const movie = state.watchedSearchCache.find((x) => x.id === mid);
        if (!movie) return;
        if (chk.checked) state.watchedSelectedMap.set(mid, movie);
        else state.watchedSelectedMap.delete(mid);
        updateWatchedBatchBar();
    });

    els.watchedSearchResults.addEventListener('click', async (e) => {
        const addBtn = e.target.closest('.js-watched-quick-add');
        if (!addBtn) return;
        const mid = Number(addBtn.dataset.id);
        const movie = state.watchedSearchCache.find((x) => x.id === mid);
        if (!movie) return;
        await apiFetch('/api/watched', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                movie_id: movie.id,
                title: movie.title,
                poster_path: movie.poster_path,
            }),
        });
        movie.is_watched = true;
        state.watchedSelectedMap.delete(mid);
        renderWatchedSearchResults();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    els.watchedBatchAddBtn.addEventListener('click', async () => {
        const items = Array.from(state.watchedSelectedMap.values()).map((m) => ({
            movie_id: m.id,
            title: m.title,
            poster_path: m.poster_path,
        }));
        if (items.length === 0) return;
        await apiFetch('/api/watched/batch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ items }),
        });
        items.forEach((it) => {
            const hit = state.watchedSearchCache.find((x) => x.id === it.movie_id);
            if (hit) hit.is_watched = true;
        });
        state.watchedSelectedMap.clear();
        renderWatchedSearchResults();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    els.clearAllWatchedBtn.addEventListener('click', async () => {
        await apiFetch('/api/watched', { method: 'DELETE' });
        await loadWatchedListRows();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    els.watchedModalBody.addEventListener('click', async (e) => {
        const restoreBtn = e.target.closest('.js-restore-watched');
        if (restoreBtn) {
            await apiFetch(`/api/watched/${restoreBtn.dataset.id}`, { method: 'DELETE' });
            await loadWatchedListRows();
            await loadPreferences();
            await refreshCurrentMainView();
        }
    });

    // 보고 싶은 영화 모달 이벤트
    els.openWishlistModalBtn.addEventListener('click', openWishlistModal);
    els.closeWishlistModalBtn.addEventListener('click', () => els.wishlistModal.classList.remove('open'));
    els.wishTabListBtn.addEventListener('click', () => switchWishTab('list'));
    els.wishTabSearchBtn.addEventListener('click', () => switchWishTab('search'));

    els.clearAllWishlistBtn.addEventListener('click', async () => {
        await apiFetch('/api/wishlist', { method: 'DELETE' });
        await loadWishlistRows();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    els.wishlistModalBody.addEventListener('click', async (e) => {
        const playBtn = e.target.closest('.js-play-video');
        if (playBtn) {
            openVideoModal(playBtn.dataset.vid, playBtn.dataset.title);
            return;
        }
        const completeBtn = e.target.closest('.js-complete-wish');
        if (completeBtn) {
            await apiFetch(`/api/wishlist/${completeBtn.dataset.id}/complete`, { method: 'POST' });
            await loadWishlistRows();
            await loadPreferences();
            await refreshCurrentMainView();
            return;
        }
        const removeBtn = e.target.closest('.js-remove-wish');
        if (removeBtn) {
            await apiFetch(`/api/wishlist/${removeBtn.dataset.id}`, { method: 'DELETE' });
            await loadWishlistRows();
            await loadPreferences();
            await refreshCurrentMainView();
        }
    });

    els.wishSearchForm.addEventListener('submit', (e) => {
        e.preventDefault();
        state.wishSelectedMap.clear();
        executeWishSearch(els.wishSearchInput.value.trim());
    });

    els.wishSearchResults.addEventListener('change', (e) => {
        const chk = e.target.closest('.js-wish-check');
        if (!chk) return;
        const mid = Number(chk.dataset.id);
        const movie = state.wishSearchCache.find((x) => x.id === mid);
        if (!movie) return;
        if (chk.checked) state.wishSelectedMap.set(mid, movie);
        else state.wishSelectedMap.delete(mid);
        updateWishBatchBar();
    });

    els.wishSearchResults.addEventListener('click', async (e) => {
        const addBtn = e.target.closest('.js-wish-quick-add');
        if (!addBtn) return;
        const mid = Number(addBtn.dataset.id);
        const movie = state.wishSearchCache.find((x) => x.id === mid);
        if (!movie) return;
        await apiFetch('/api/wishlist', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                movie_id: movie.id,
                title: movie.title,
                poster_path: movie.poster_path,
                release_date: movie.release_date,
                vote_average: movie.vote_average,
            }),
        });
        movie.is_wishlisted = true;
        state.wishSelectedMap.delete(mid);
        renderWishSearchResults();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    els.wishBatchAddBtn.addEventListener('click', async () => {
        const items = Array.from(state.wishSelectedMap.values()).map((m) => ({
            movie_id: m.id,
            title: m.title,
            poster_path: m.poster_path,
            release_date: m.release_date,
            vote_average: m.vote_average,
        }));
        if (items.length === 0) return;
        await apiFetch('/api/wishlist', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ items }),
        });
        items.forEach((it) => {
            const hit = state.wishSearchCache.find((x) => x.id === it.movie_id);
            if (hit) hit.is_wishlisted = true;
        });
        state.wishSelectedMap.clear();
        renderWishSearchResults();
        await loadPreferences();
        await refreshCurrentMainView();
    });

    // 인증 모달 이벤트
    els.tabLoginBtn.addEventListener('click', () => switchAuthTab('login'));
    els.tabRegisterBtn.addEventListener('click', () => switchAuthTab('register'));
    els.closeAuthModalBtn.addEventListener('click', () => els.authModal.classList.remove('open'));

    els.emailAuthForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const email = els.authEmailInput.value.trim();
        const password = els.authPasswordInput.value;
        const displayName = els.authNicknameInput.value.trim();

        if (!email) {
            setAuthAlert('이메일 주소를 입력해 주세요.');
            return;
        }
        if (!password || password.length < 8) {
            setAuthAlert('비밀번호를 8자 이상 입력해 주세요.');
            return;
        }

        const endpoint = state.authMode === 'register' ? '/api/auth/register' : '/api/auth/login';
        els.authSubmitBtn.disabled = true;
        setAuthAlert('처리 중...', 'success');

        try {
            const data = await apiFetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    email: email,
                    password: password,
                    display_name: displayName,
                    client_id: state.clientId,
                }),
            });
            await completeLoginSession(data);
        } catch (err) {
            setAuthAlert(err.message || '인증 처리 중 오류가 발생했습니다.', 'error');
        } finally {
            els.authSubmitBtn.disabled = false;
        }
    });

    // 계정 관리 모달 이벤트
    els.closeAccountModalBtn.addEventListener('click', () => els.accountModal.classList.remove('open'));

    els.accountProfileForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        const newName = els.accountNicknameInput.value.trim();
        if (!newName || newName.length > 32) {
            setAccountAlert('닉네임은 1자 이상 32자 이하로 입력해 주세요.');
            return;
        }
        els.saveProfileBtn.disabled = true;
        try {
            const data = await apiFetch('/api/auth/profile', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ display_name: newName }),
            });
            state.currentUser = data.user;
            if (data.token) {
                state.authToken = data.token;
                localStorage.setItem(STORAGE_AUTH_TOKEN, data.token);
            }
            renderAuthHeader();
            populateAccountModal();
            setAccountAlert(data.message || '닉네임이 변경되었습니다.', 'success');
        } catch (err) {
            setAccountAlert(err.message || '닉네임 변경에 실패했습니다.');
        } finally {
            els.saveProfileBtn.disabled = false;
        }
    });

    els.accountPasswordForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (!state.currentUser) return;

        const hasPw = Boolean(state.currentUser.has_password);
        const curPw = els.currentPasswordInput.value;
        const newPw = els.newPasswordInput.value;
        const confirmPw = els.confirmNewPasswordInput.value;

        if (hasPw && !curPw) {
            setAccountAlert('현재 비밀번호를 입력해 주세요.');
            return;
        }
        if (!newPw || newPw.length < 8) {
            setAccountAlert('새 비밀번호는 8자 이상으로 입력해 주세요.');
            return;
        }
        if (newPw !== confirmPw) {
            setAccountAlert('새 비밀번호와 비밀번호 확인이 일치하지 않습니다.');
            return;
        }

        els.savePasswordBtn.disabled = true;
        try {
            const data = await apiFetch('/api/auth/password', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    current_password: curPw,
                    new_password: newPw,
                }),
            });
            state.currentUser = data.user;
            populateAccountModal();
            setAccountAlert(data.message || '비밀번호가 저장되었습니다.', 'success');
        } catch (err) {
            setAccountAlert(err.message || '비밀번호 저장에 실패했습니다.');
        } finally {
            els.savePasswordBtn.disabled = false;
        }
    });

    els.accountDeleteForm.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (!state.currentUser) return;

        const hasPw = Boolean(state.currentUser.has_password);
        const inputVal = els.deleteConfirmInput.value;
        if (!inputVal.trim()) {
            setAccountAlert(hasPw ? '현재 비밀번호를 입력해 주세요.' : '본인 확인용 가입 이메일 주소를 입력해 주세요.');
            return;
        }

        const payload = hasPw
            ? { password: inputVal }
            : { confirm_email: inputVal.trim() };

        els.deleteAccountBtn.disabled = true;
        try {
            await apiFetch('/api/auth/account', {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });

            state.authToken = '';
            state.currentUser = null;
            localStorage.removeItem(STORAGE_AUTH_TOKEN);
            localStorage.removeItem(STORAGE_CLIENT_KEY);
            state.clientId = getOrCreateClientId();

            if (window.google && google.accounts && google.accounts.id) {
                google.accounts.id.disableAutoSelect();
            }

            state.prefs = {
                preferred_genres: [],
                excluded_genres: [],
                preferred_providers: [],
                taste_mode: 'balanced',
                min_rating: 0,
                preferred_languages: [],
                year_from: null,
                year_to: null,
                exclude_wishlist: true,
                learned_genres: [],
            };

            els.accountModal.classList.remove('open');
            renderAuthHeader();
            await checkHealth();
            await loadPreferences();
            await refreshCurrentMainView();
        } catch (err) {
            setAccountAlert(err.message || '회원 탈퇴 처리에 실패했습니다.');
        } finally {
            els.deleteAccountBtn.disabled = false;
        }
    });

    // 메인 필터 & 카드 클릭 이벤트
    els.genreSelect.addEventListener('change', refreshCurrentMainView);
    els.applyFilterBtn.addEventListener('click', refreshCurrentMainView);

    els.includeOstToggle.addEventListener('change', () => {
        localStorage.setItem(STORAGE_OST_PREF, String(els.includeOstToggle.checked));
        refreshCurrentMainView();
    });

    document.querySelectorAll('.preset-chips .chip').forEach((chip) => {
        chip.addEventListener('click', () => {
            document.querySelectorAll('.preset-chips .chip').forEach((c) => c.classList.remove('active'));
            chip.classList.add('active');
            els.yearFromInput.value = chip.dataset.from || '';
            els.yearToInput.value = chip.dataset.to || '';
            refreshCurrentMainView();
        });
    });

    els.movieContainer.addEventListener('click', (e) => {
        const playBtn = e.target.closest('.js-play-video');
        if (playBtn) {
            openVideoModal(playBtn.dataset.vid, playBtn.dataset.title);
            return;
        }
        const wishBtn = e.target.closest('.js-toggle-wishlist');
        if (wishBtn) {
            toggleWishlistFromCard(wishBtn);
            return;
        }
        const watchedBtn = e.target.closest('.js-mark-watched');
        if (watchedBtn) {
            markMovieWatched(watchedBtn);
            return;
        }
        const ostBtn = e.target.closest('.js-load-ost');
        if (ostBtn) {
            const slot = document.getElementById(`ost-slot-${ostBtn.dataset.id}`);
            if (slot) loadSingleOst(ostBtn.dataset.id, ostBtn.dataset.title, slot);
        }
    });

    els.closeVideoModalBtn.addEventListener('click', closeVideoModal);
    [els.videoModal, els.watchedModal, els.wishlistModal, els.prefModal, els.authModal, els.accountModal].forEach((m) => {
        m.addEventListener('click', (e) => {
            if (e.target === m) {
                if (m === els.videoModal) closeVideoModal();
                else m.classList.remove('open');
            }
        });
    });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeVideoModal();
            [els.watchedModal, els.wishlistModal, els.prefModal, els.authModal, els.accountModal].forEach((m) => m.classList.remove('open'));
        }
    });

    // 초기 실행
    (async function init() {
        await restoreSession();
        await checkHealth();
        await loadGenres();
        await loadOttProviders();
        await loadPreferences();
        await loadRecommendations();
    })();
})();
