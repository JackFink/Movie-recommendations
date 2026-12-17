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
        // 슬라이드 1: 상영관 개봉예정작 (1장 단독 노출 롤링 · 2초 오토플레이)
        upcomingSort: 'date',    // 'date' | 'popularity'
        upcomingMovies: [],
        upcomingIndex: 0,
        upcomingAutoplayEnabled: true,
        upcomingHoverPaused: false,
        // 슬라이드 2: 한국 7대 OTT 실시간 인기순위 (2초 오토플레이)
        sliderView: '8',         // OTT provider_id string (기본 넷플릭스=8)
        sliderUserChosenOtt: false,
        sliderMovies: [],
        sliderAutoplayEnabled: true,
        sliderHoverPaused: false,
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
        activeDetail: null,
        detailCastExpanded: false,
        draftRating: null,
        hoverRating: null,
        activePersonData: null,
        personActiveTab: 'acted',
        personSort: 'popularity',
        returnToPerson: null,
        pendingOpenPrefAfterLogin: false,
        summaryPopoverOpen: false,
        summaryWishItems: [],
        summaryWatchedItems: [],
        summaryLoading: false,
        watchedCount: 0,
        wishlistCount: 0,
        // 국내 · 해외 공식 YouTube Music 차트(차트별 유동 곡수) 및 누적 음원 카탈로그 상태
        activeMusicChart: 'kr_ytm_songs',
        musicChartsMeta: [
            { code: 'kr_ytm_songs', label: '한국 인기곡' },
            { code: 'global_ytm_songs', label: '글로벌 인기곡' },
            { code: 'kr_ytm_mv', label: '한국 일간 인기 MV' },
            { code: 'kr_ytm_shorts', label: '한국 쇼츠 인기곡' },
            { code: 'us_ytm_songs', label: '미국 인기곡' },
            { code: 'gb_ytm_songs', label: '영국 인기곡' },
            { code: 'jp_ytm_songs', label: '일본 인기곡' },
            { code: 'movie_ost', label: '인기 영화 공식 OST' },
        ],
        musicChartItems: [],
        musicCatalogStats: { total_tracks: 0, total_artists: 0, total_albums: 0, years: [] },
        musicCatalogItems: [],
        activeMusicAlbum: null,
        activeAlbumTracks: [],
        activeAlbumTrackKey: '',
        albumPlayMode: 'video',
        albumLoopEnabled: true,
        albumPlaySeq: 0,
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
        navTabMovieLink: document.getElementById('navTabMovieLink'),
        navTabMusicLink: document.getElementById('navTabMusicLink'),

        // [슬라이드 1] 상영관 개봉예정작 1장 단독 노출 롤링 슬라이드
        upcomingSingleSliderSection: document.getElementById('upcomingSingleSliderSection'),
        upcomingSingleViewport: document.getElementById('upcomingSingleViewport'),
        upcomingSingleTrack: document.getElementById('upcomingSingleTrack'),
        upcomingSummaryText: document.getElementById('upcomingSummaryText'),
        upcomingAutoplayBtn: document.getElementById('upcomingAutoplayBtn'),
        upcomingAutoplayLabel: document.getElementById('upcomingAutoplayLabel'),
        upcomingPrevBtn: document.getElementById('upcomingPrevBtn'),
        upcomingNextBtn: document.getElementById('upcomingNextBtn'),
        upcomingDotsWrap: document.getElementById('upcomingDotsWrap'),
        upcomingIndexCounter: document.getElementById('upcomingIndexCounter'),
        upcomingExcludeWatchedCheck: document.getElementById('upcomingExcludeWatchedCheck'),

        // [슬라이드 2] 한국 7대 OTT 인기순위 슬라이드
        ottModeStrip: document.getElementById('ottModeStrip'),
        mainSliderSection: document.getElementById('mainSliderSection'),
        mainSliderViewport: document.getElementById('mainSliderViewport'),
        mainSliderTrack: document.getElementById('mainSliderTrack'),
        sliderSummaryText: document.getElementById('sliderSummaryText'),
        sliderAutoplayBtn: document.getElementById('sliderAutoplayBtn'),
        sliderAutoplayLabel: document.getElementById('sliderAutoplayLabel'),
        sliderPrevBtn: document.getElementById('sliderPrevBtn'),
        sliderNextBtn: document.getElementById('sliderNextBtn'),
        recommendControlsWrap: document.getElementById('recommendControlsWrap'),
        upcomingControlsBar: document.getElementById('upcomingControlsBar'),
        upSortDateBtn: document.getElementById('upSortDateBtn'),
        upSortPopBtn: document.getElementById('upSortPopBtn'),
        upcomingGenreSelect: document.getElementById('upcomingGenreSelect'),
        ottExcludeWatchedWrap: document.getElementById('ottExcludeWatchedWrap'),
        ottExcludeWatchedCheck: document.getElementById('ottExcludeWatchedCheck'),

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

        // 계정 설정창 내 통합 추천 취향 컨트롤
        accountPrefSection: document.getElementById('accountPrefSection'),
        accountPrefAlert: document.getElementById('accountPrefAlert'),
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

        // 로그인 모달 & 우측 상단 계정 요약 팝업
        authActionArea: document.getElementById('authActionArea'),
        accountIconSlot: document.getElementById('accountIconSlot'),
        accountSummaryPopover: document.getElementById('accountSummaryPopover'),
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
        accountLogoutBtn: document.getElementById('accountLogoutBtn'),
        accountEmailText: document.getElementById('accountEmailText'),
        accountBadgesRow: document.getElementById('accountBadgesRow'),
        accountAlertBox: document.getElementById('accountAlertBox'),
        accountProfileForm: document.getElementById('accountProfileForm'),
        accountNicknameInput: document.getElementById('accountNicknameInput'),
        saveProfileBtn: document.getElementById('saveProfileBtn'),
        accountVisibilityChips: document.getElementById('accountVisibilityChips'),
        accountVisibilityDesc: document.getElementById('accountVisibilityDesc'),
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

        // 영화 상세 · 별점 · 한줄평 모달
        movieDetailModal: document.getElementById('movieDetailModal'),
        detailModalTitle: document.getElementById('detailModalTitle'),
        detailModalBody: document.getElementById('detailModalBody'),
        closeDetailModalBtn: document.getElementById('closeDetailModalBtn'),
        backToPersonBtn: document.getElementById('backToPersonBtn'),

        // 감독 · 배우 필모그래피 모달
        personFilmographyModal: document.getElementById('personFilmographyModal'),
        personModalTitle: document.getElementById('personModalTitle'),
        personModalBody: document.getElementById('personModalBody'),
        closePersonModalBtn: document.getElementById('closePersonModalBtn'),

        // 국내 · 해외 음악 순위 섹션 및 누적 음원 데이터셋 모달
        musicChartSection: document.getElementById('musicChartSection'),
        musicCatalogStatsBadge: document.getElementById('musicCatalogStatsBadge'),
        openMusicCatalogBtn: document.getElementById('openMusicCatalogBtn'),
        musicChartTabs: document.getElementById('musicChartTabs'),
        musicChartSummaryText: document.getElementById('musicChartSummaryText'),
        musicChartGrid: document.getElementById('musicChartGrid'),
        musicCatalogModal: document.getElementById('musicCatalogModal'),
        closeMusicCatalogModalBtn: document.getElementById('closeMusicCatalogModalBtn'),
        exportMusicCsvBtn: document.getElementById('exportMusicCsvBtn'),
        exportMusicJsonBtn: document.getElementById('exportMusicJsonBtn'),
        musicCatalogFilterForm: document.getElementById('musicCatalogFilterForm'),
        musicCatalogSearchInput: document.getElementById('musicCatalogSearchInput'),
        musicCatalogYearSelect: document.getElementById('musicCatalogYearSelect'),
        musicCatalogSummaryBar: document.getElementById('musicCatalogSummaryBar'),
        musicCatalogListBody: document.getElementById('musicCatalogListBody'),
        musicAlbumModal: document.getElementById('musicAlbumModal'),
        musicAlbumModalTitle: document.getElementById('musicAlbumModalTitle'),
        musicAlbumModalBody: document.getElementById('musicAlbumModalBody'),
        closeMusicAlbumModalBtn: document.getElementById('closeMusicAlbumModalBtn'),
    };

    if (els.apiBaseInput) {
        els.apiBaseInput.value = state.apiBase;
    }
    if (els.includeOstToggle) {
        els.includeOstToggle.checked = localStorage.getItem(STORAGE_OST_PREF) === 'true';
    }

    function syncDomainNavLinks() {
        const params = new URLSearchParams(window.location.search);
        const apiParam = params.get('api');
        const suffix = apiParam ? `?api=${encodeURIComponent(apiParam)}` : '';
        if (els.navTabMovieLink) {
            els.navTabMovieLink.href = `./index.html${suffix}`;
        }
        if (els.navTabMusicLink) {
            els.navTabMusicLink.href = `./music.html${suffix}`;
        }
    }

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

    const USER_SILHOUETTE_SVG = `
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"></path>
            <circle cx="12" cy="7" r="4"></circle>
        </svg>
    `;

    function renderAuthHeader() {
        const slot = els.accountIconSlot || els.authActionArea;
        if (!slot) return;
        const expanded = state.summaryPopoverOpen ? 'true' : 'false';
        if (state.currentUser) {
            const name = state.currentUser.display_name || state.currentUser.email;
            const initial = (name || 'U').slice(0, 1).toUpperCase();
            const avatarInner = state.currentUser.avatar_url
                ? `<img class="account-icon-avatar" src="${escapeHtml(state.currentUser.avatar_url)}" alt="">`
                : `<span class="account-icon-initial" aria-hidden="true">${escapeHtml(initial)}</span>`;
            const label = `${name} (${state.currentUser.email}) · 계정 및 내 영화 요약 열기`;
            slot.innerHTML = `
                <button type="button" id="accountSummaryToggleBtn" class="account-icon-btn logged-in" aria-label="${escapeHtml(label)}" aria-expanded="${expanded}" aria-controls="accountSummaryPopover" title="${escapeHtml(label)}">
                    ${avatarInner}
                </button>
            `;
        } else {
            slot.innerHTML = `
                <button type="button" id="accountSummaryToggleBtn" class="account-icon-btn guest" aria-label="계정 및 내 영화 요약 열기" aria-expanded="${expanded}" aria-controls="accountSummaryPopover" title="계정 및 내 영화 요약 보기">
                    ${USER_SILHOUETTE_SVG}
                </button>
            `;
        }
        const toggleBtn = document.getElementById('accountSummaryToggleBtn');
        if (toggleBtn) {
            toggleBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                toggleAccountSummaryPopover();
            });
        }
        if (state.summaryPopoverOpen) {
            renderAccountSummaryPopover();
        }
    }

    function buildTastePillsSummaryHtml() {
        const p = state.prefs || {};
        const prefNames = (p.preferred_genres || []).map((id) => state.genreMap[id]).filter(Boolean);
        const exclNames = (p.excluded_genres || []).map((id) => state.genreMap[id]).filter(Boolean);
        const ottNames = (p.preferred_providers || []).map((id) => state.ottMapById[id]?.name).filter(Boolean);
        const langNames = (p.preferred_languages || []).map((c) => LANG_LABELS[c] || c);
        const modeLabel = TASTE_MODE_LABELS[p.taste_mode] || TASTE_MODE_LABELS.balanced;

        const pills = [`<span class="taste-pill">${escapeHtml(modeLabel)}</span>`];
        if (ottNames.length > 0) {
            pills.push(`<span class="taste-pill">OTT: ${escapeHtml(ottNames.join(' · '))}</span>`);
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
        if (Number(p.min_rating || 0) > 0) {
            pills.push(`<span class="taste-pill">최소 ★${Number(p.min_rating).toFixed(1)}</span>`);
        }
        if (prefNames.length === 0 && (p.learned_genres || []).length > 0) {
            const learned = p.learned_genres.map((g) => g.name).join(' · ');
            pills.push(`<span class="taste-pill">학습 관심: ${escapeHtml(learned)}</span>`);
        }
        return pills.join('');
    }

    function renderMiniMovieRowsHtml(items, kind) {
        if (state.summaryLoading && (!items || items.length === 0)) {
            return '<div class="popover-empty-note">목록을 불러오는 중...</div>';
        }
        if (!items || items.length === 0) {
            return `<div class="popover-empty-note">${kind === 'wish' ? '담아둔 보고 싶은 영화가 없습니다.' : '아직 시청 완료한 영화가 없습니다.'}</div>`;
        }
        return `<div class="popover-mini-list">${items.slice(0, 3).map((item) => {
            const fb = item.poster_path ? `https://image.tmdb.org/t/p/w200${item.poster_path}` : '';
            const posterHtml = item.poster_path
                ? `<img class="popover-mini-poster" ${mediaImgAttrs(item.poster_small_cache_url, fb)} alt="">`
                : `<span class="popover-mini-poster" aria-hidden="true"></span>`;
            const title = item.movie_title || item.title || `영화 #${item.movie_id}`;
            let metaText = '';
            if (kind === 'watched') {
                const hasRating = item.user_rating !== null && item.user_rating !== undefined;
                metaText = hasRating
                    ? `내 별점 ★ ${Number(item.user_rating).toFixed(1)}`
                    : (item.release_date ? `${item.release_date.slice(0, 4)} · 시청 완료` : '시청 완료');
            } else {
                const yr = item.release_date ? item.release_date.slice(0, 4) : '';
                const tm = item.vote_average ? `TMDB ★ ${Number(item.vote_average).toFixed(1)}` : '';
                metaText = [yr, tm].filter(Boolean).join(' · ') || '보고 싶은 영화';
            }
            return `
                <button type="button" class="popover-mini-item" data-pop-movie-id="${item.movie_id}">
                    ${posterHtml}
                    <span class="popover-mini-info">
                        <span class="popover-mini-title" style="display:block;">${escapeHtml(title)}</span>
                        <span class="popover-mini-meta" style="display:block;">${escapeHtml(metaText)}</span>
                    </span>
                </button>
            `;
        }).join('')}</div>`;
    }

    function updateCollectionCounts(watchedCnt, wishlistCnt) {
        if (typeof watchedCnt === 'number' && !Number.isNaN(watchedCnt)) {
            state.watchedCount = watchedCnt;
            if (els.watchedCountBadge) els.watchedCountBadge.textContent = watchedCnt;
        }
        if (typeof wishlistCnt === 'number' && !Number.isNaN(wishlistCnt)) {
            state.wishlistCount = wishlistCnt;
            if (els.wishlistCountBadge) els.wishlistCountBadge.textContent = wishlistCnt;
        }
    }

    function renderAccountSummaryPopover() {
        if (!els.accountSummaryPopover) return;
        const u = state.currentUser;
        const wishCount = state.summaryLoading
            ? state.wishlistCount
            : state.summaryWishItems.length;
        const watchedCount = state.summaryLoading
            ? state.watchedCount
            : state.summaryWatchedItems.length;

        let headHtml = '';
        if (u) {
            const name = u.display_name || u.email;
            const initial = (name || 'U').slice(0, 1).toUpperCase();
            const avatar = u.avatar_url
                ? `<img class="popover-user-avatar" src="${escapeHtml(u.avatar_url)}" alt="">`
                : `<span class="popover-user-avatar" aria-hidden="true">${escapeHtml(initial)}</span>`;
            const visLabels = { public_all: '리뷰 일괄 공개', per_review: '리뷰 개별 선택', private_all: '리뷰 일괄 비공개' };
            const visText = visLabels[u.review_visibility_mode || 'per_review'] || visLabels.per_review;
            headHtml = `
                <div class="popover-user-head">
                    ${avatar}
                    <div class="popover-user-meta">
                        <div class="popover-user-name">${escapeHtml(name)}</div>
                        <div class="popover-user-sub">${escapeHtml(u.email)} · ${escapeHtml(visText)}</div>
                    </div>
                </div>
            `;
        } else {
            headHtml = `
                <div class="popover-user-head">
                    <span class="popover-user-avatar guest" aria-hidden="true">${USER_SILHOUETTE_SVG}</span>
                    <div class="popover-user-meta">
                        <div class="popover-user-name">비로그인 게스트</div>
                        <div class="popover-user-sub">로그인하면 취향·목록이 계정에 영구 저장됩니다</div>
                    </div>
                </div>
            `;
        }

        const footerHtml = u
            ? `
                <div class="popover-footer-actions">
                    <button type="button" class="btn btn-primary" data-pop-action="open-account">계정 · 취향 설정</button>
                    <button type="button" class="btn" data-pop-action="logout">로그아웃</button>
                </div>
            `
            : `
                <div class="popover-footer-actions">
                    <button type="button" class="btn btn-primary" data-pop-action="open-auth">로그인 / 회원가입</button>
                </div>
            `;

        els.accountSummaryPopover.innerHTML = `
            ${headHtml}
            <div class="popover-section">
                <div class="popover-sec-header">
                    <span class="popover-sec-title">적용 중인 추천 취향</span>
                    <button type="button" class="popover-link-btn" data-pop-action="open-prefs">취향 변경</button>
                </div>
                <div class="popover-taste-pills">${buildTastePillsSummaryHtml()}</div>
            </div>
            <div class="popover-section">
                <div class="popover-sec-header">
                    <span class="popover-sec-title">보고 싶은 영화 <span class="badge-count">${wishCount}</span></span>
                    <button type="button" class="popover-link-btn" data-pop-action="open-wishlist">전체 보기</button>
                </div>
                ${renderMiniMovieRowsHtml(state.summaryWishItems, 'wish')}
            </div>
            <div class="popover-section">
                <div class="popover-sec-header">
                    <span class="popover-sec-title">시청 완료 · 내 별점 <span class="badge-count">${watchedCount}</span></span>
                    <div style="display:flex;gap:5px;">
                        <button type="button" class="popover-link-btn" data-pop-action="open-watched-search">+ 추가</button>
                        <button type="button" class="popover-link-btn" data-pop-action="open-watched">전체 보기</button>
                    </div>
                </div>
                ${renderMiniMovieRowsHtml(state.summaryWatchedItems, 'watched')}
            </div>
            ${footerHtml}
        `;
    }

    async function refreshAccountSummaryData() {
        state.summaryLoading = true;
        renderAccountSummaryPopover();
        try {
            const [wishData, watchedData] = await Promise.all([
                apiFetch('/api/wishlist'),
                apiFetch('/api/watched'),
            ]);
            state.summaryWishItems = wishData?.items || [];
            state.summaryWatchedItems = watchedData?.items || [];
            updateCollectionCounts(state.summaryWatchedItems.length, state.summaryWishItems.length);
        } catch (err) {
            // 오프라인 시 기존 캐시 유지
        } finally {
            state.summaryLoading = false;
            if (state.summaryPopoverOpen) {
                renderAccountSummaryPopover();
            }
        }
    }

    function openAccountSummaryPopover() {
        if (!els.accountSummaryPopover) return;
        state.summaryPopoverOpen = true;
        els.accountSummaryPopover.classList.add('open');
        const toggleBtn = document.getElementById('accountSummaryToggleBtn');
        if (toggleBtn) toggleBtn.setAttribute('aria-expanded', 'true');
        refreshAccountSummaryData();
    }

    function closeAccountSummaryPopover() {
        if (!els.accountSummaryPopover) return;
        state.summaryPopoverOpen = false;
        els.accountSummaryPopover.classList.remove('open');
        const toggleBtn = document.getElementById('accountSummaryToggleBtn');
        if (toggleBtn) toggleBtn.setAttribute('aria-expanded', 'false');
    }

    function toggleAccountSummaryPopover() {
        if (state.summaryPopoverOpen) {
            closeAccountSummaryPopover();
        } else {
            openAccountSummaryPopover();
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

    function setAccountPrefAlert(message, kind = 'error') {
        if (!els.accountPrefAlert) return;
        if (!message) {
            els.accountPrefAlert.className = 'auth-alert';
            els.accountPrefAlert.textContent = '';
            return;
        }
        els.accountPrefAlert.className = `auth-alert ${kind}`;
        els.accountPrefAlert.textContent = message;
    }

    const VISIBILITY_DESCRIPTIONS = {
        public_all: '작성한 모든 별점과 한줄평을 영화 상세 창에 일괄 공개합니다 (닉네임만 표시, 이메일 비노출).',
        per_review: '영화마다 \'이 리뷰 공개하기\' 체크 여부에 따라 공개/비공개를 개별 적용합니다.',
        private_all: '개별 체크 여부와 무관하게 내가 작성한 모든 별점·한줄평을 나에게만 보이도록 숨깁니다.',
    };

    const STAR_POLYGON_POINTS = '12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2';

    function renderHalfStarsHtml(ratingVal, sizePx = 15) {
        const val = Number(ratingVal || 0);
        const units = [];
        for (let i = 1; i <= 5; i += 1) {
            let stateCls = 'empty';
            if (val >= i) stateCls = 'full';
            else if (val >= i - 0.5) stateCls = 'half';
            units.push(`
                <span class="star-unit" style="width:${sizePx}px;height:${sizePx}px;" aria-hidden="true">
                    <svg class="star-bg" viewBox="0 0 24 24"><polygon points="${STAR_POLYGON_POINTS}"></polygon></svg>
                    <svg class="star-fg ${stateCls}" viewBox="0 0 24 24"><polygon points="${STAR_POLYGON_POINTS}"></polygon></svg>
                </span>
            `);
        }
        return `<span class="stars-inline" aria-label="별점 ${val.toFixed(1)}점">${units.join('')}</span>`;
    }

    function renderVisibilityChipsInAccount(mode) {
        const m = VISIBILITY_DESCRIPTIONS[mode] ? mode : 'per_review';
        els.accountVisibilityChips.querySelectorAll('.chip').forEach((btn) => {
            btn.classList.toggle('active', btn.dataset.vis === m);
        });
        els.accountVisibilityDesc.textContent = VISIBILITY_DESCRIPTIONS[m];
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
        const visLabels = { public_all: '리뷰: 일괄 공개', per_review: '리뷰: 개별 선택', private_all: '리뷰: 일괄 비공개' };
        const visMode = u.review_visibility_mode || 'per_review';
        badges.push(`<span class="account-badge">${escapeHtml(visLabels[visMode] || visLabels.per_review)}</span>`);
        els.accountBadgesRow.innerHTML = badges.join('');

        renderVisibilityChipsInAccount(visMode);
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

    async function openAccountModal(options = {}) {
        const wantScrollToPrefs = Boolean(options && options.scrollToPrefs);
        if (!state.currentUser) {
            state.pendingOpenPrefAfterLogin = wantScrollToPrefs;
            await openAuthModal();
            if (wantScrollToPrefs) {
                setAuthAlert('추천 취향 설정은 로그인 후 계정 설정창에서 이용할 수 있습니다.', 'success');
            }
            return;
        }
        setAccountAlert('');
        setAccountPrefAlert('');
        await loadPreferences();
        syncDraftPrefsFromState();
        populateAccountModal();
        els.accountModal.classList.add('open');

        const modalBody = els.accountModal.querySelector('.modal-body');
        if (wantScrollToPrefs && els.accountPrefSection) {
            requestAnimationFrame(() => {
                els.accountPrefSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
            });
        } else if (modalBody) {
            modalBody.scrollTop = 0;
        }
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
        if (state.pendingOpenPrefAfterLogin) {
            state.pendingOpenPrefAfterLogin = false;
            await openAccountModal({ scrollToPrefs: true });
        }
    }

    async function handleLogout() {
        state.authToken = '';
        state.currentUser = null;
        localStorage.removeItem(STORAGE_AUTH_TOKEN);
        if (window.google && google.accounts && google.accounts.id) {
            google.accounts.id.disableAutoSelect();
        }
        if (els.accountModal) {
            els.accountModal.classList.remove('open');
        }
        state.summaryWishItems = [];
        state.summaryWatchedItems = [];
        closeAccountSummaryPopover();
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
            theme: 'outline',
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
    // [슬라이드 1] 상영관 개봉예정작(1장 단독 노출 롤링) & [슬라이드 2] 한국 7대 OTT 인기순위 (각 2초 오토플레이)
    // -------------------------

    const SLIDER_AUTOPLAY_MS = 2000;
    let upcomingAutoplayTimer = null;
    let sliderAutoplayTimer = null;

    async function loadOttProviders() {
        try {
            const list = await apiFetch('/api/ott/providers');
            state.ottProviders = list || [];
            state.ottMapById = {};
            state.ottProviders.forEach((p) => { state.ottMapById[p.id] = p; });
            if (state.ottProviders.length > 0 && !state.ottMapById[Number(state.sliderView)]) {
                state.sliderView = String(state.ottProviders[0].id);
            }
            renderOttStrip();
            renderTasteSummaryBanner();
        } catch (err) {
            state.ottProviders = [];
        }
    }

    function renderOttStrip() {
        if (!els.ottModeStrip) return;
        const ottBtns = state.ottProviders.map((p) => {
            const isActive = String(state.sliderView) === String(p.id);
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
        els.ottModeStrip.innerHTML = ottBtns;
    }

    function isAnyOverlayOpen() {
        if (state.summaryPopoverOpen) return true;
        return [
            els.videoModal,
            els.watchedModal,
            els.wishlistModal,
            els.authModal,
            els.accountModal,
            els.movieDetailModal,
            els.personFilmographyModal,
            els.musicCatalogModal,
            els.musicAlbumModal,
        ].some((m) => m && m.classList.contains('open'));
    }

    // --- 슬라이드 1: 개봉예정작 1장 단독 노출 롤링 제어 ---
    function applyUpcomingSlidePosition() {
        if (!els.upcomingSingleTrack) return;
        const total = state.upcomingMovies.length;
        if (total === 0) {
            els.upcomingSingleTrack.style.transform = 'translate3d(0, 0, 0)';
            if (els.upcomingIndexCounter) els.upcomingIndexCounter.textContent = '0/0';
            if (els.upcomingDotsWrap) els.upcomingDotsWrap.innerHTML = '';
            return;
        }
        if (state.upcomingIndex >= total || state.upcomingIndex < 0) {
            state.upcomingIndex = 0;
        }
        els.upcomingSingleTrack.style.transform = `translate3d(-${state.upcomingIndex * 100}%, 0, 0)`;
        if (els.upcomingIndexCounter) {
            els.upcomingIndexCounter.textContent = `${state.upcomingIndex + 1}/${total}`;
        }
        if (els.upcomingDotsWrap) {
            els.upcomingDotsWrap.querySelectorAll('.single-slider-dot').forEach((dot, i) => {
                const active = i === state.upcomingIndex;
                dot.classList.toggle('active', active);
                dot.setAttribute('aria-selected', String(active));
            });
        }
    }

    function goToUpcomingSlide(targetIndex) {
        const total = state.upcomingMovies.length;
        if (total === 0) return;
        state.upcomingIndex = ((targetIndex % total) + total) % total;
        applyUpcomingSlidePosition();
    }

    function stepUpcomingSlide(delta = 1) {
        const total = state.upcomingMovies.length;
        if (total <= 1) return;
        goToUpcomingSlide(state.upcomingIndex + delta);
    }

    function updateUpcomingAutoplayUi() {
        if (!els.upcomingAutoplayBtn || !els.upcomingAutoplayLabel) return;
        const on = Boolean(state.upcomingAutoplayEnabled);
        els.upcomingAutoplayBtn.classList.toggle('active', on);
        els.upcomingAutoplayBtn.setAttribute('aria-pressed', String(on));
        els.upcomingAutoplayLabel.textContent = on ? '⏸ 2초 자동' : '▶ 자동 정지됨';
    }

    function restartUpcomingAutoplayTimer() {
        if (upcomingAutoplayTimer) {
            clearInterval(upcomingAutoplayTimer);
            upcomingAutoplayTimer = null;
        }
        updateUpcomingAutoplayUi();
        if (!state.upcomingAutoplayEnabled) return;
        upcomingAutoplayTimer = setInterval(() => {
            if (!state.upcomingAutoplayEnabled) return;
            if (state.upcomingHoverPaused) return;
            if (document.hidden) return;
            if (isAnyOverlayOpen()) return;
            stepUpcomingSlide(1);
        }, SLIDER_AUTOPLAY_MS);
    }

    // --- 슬라이드 2: 한국 7대 OTT 인기순위 레일 제어 ---
    function stepMainSlider(direction = 1) {
        const track = els.mainSliderTrack;
        if (!track) return;
        const maxScroll = track.scrollWidth - track.clientWidth;
        if (maxScroll <= 4) return;

        const firstCard = track.querySelector('.slider-movie-card');
        const cardWidth = firstCard ? firstCard.getBoundingClientRect().width : 222;
        const stepPx = cardWidth + 16;

        if (direction > 0) {
            if (track.scrollLeft >= maxScroll - 12) {
                track.scrollTo({ left: 0, behavior: 'smooth' });
            } else {
                track.scrollBy({ left: stepPx, behavior: 'smooth' });
            }
        } else {
            if (track.scrollLeft <= 12) {
                track.scrollTo({ left: maxScroll, behavior: 'smooth' });
            } else {
                track.scrollBy({ left: -stepPx, behavior: 'smooth' });
            }
        }
    }

    function updateSliderAutoplayUi() {
        if (!els.sliderAutoplayBtn || !els.sliderAutoplayLabel) return;
        const on = Boolean(state.sliderAutoplayEnabled);
        els.sliderAutoplayBtn.classList.toggle('active', on);
        els.sliderAutoplayBtn.setAttribute('aria-pressed', String(on));
        els.sliderAutoplayLabel.textContent = on ? '⏸ 2초 자동' : '▶ 자동 정지됨';
    }

    function restartSliderAutoplayTimer() {
        if (sliderAutoplayTimer) {
            clearInterval(sliderAutoplayTimer);
            sliderAutoplayTimer = null;
        }
        updateSliderAutoplayUi();
        if (!state.sliderAutoplayEnabled) return;
        sliderAutoplayTimer = setInterval(() => {
            if (!state.sliderAutoplayEnabled) return;
            if (state.sliderHoverPaused) return;
            if (document.hidden) return;
            if (isAnyOverlayOpen()) return;
            stepMainSlider(1);
        }, SLIDER_AUTOPLAY_MS);
    }

    async function refreshMainSlider() {
        await loadOttPopular(state.sliderView);
    }

    async function switchSliderTab(viewKey) {
        if (!viewKey || viewKey === 'recommend') {
            await loadRecommendations();
            return;
        }
        if (viewKey === 'upcoming') {
            await loadUpcomingMovies();
            return;
        }
        state.sliderView = String(viewKey);
        state.sliderUserChosenOtt = true;
        renderOttStrip();
        if (els.mainSliderTrack) {
            els.mainSliderTrack.scrollTo({ left: 0, behavior: 'auto' });
        }
        await refreshMainSlider();
        restartSliderAutoplayTimer();
    }

    async function switchMainView(viewKey) {
        if (viewKey === 'recommend') {
            await loadRecommendations();
        } else {
            await switchSliderTab(viewKey);
        }
    }

    async function refreshCurrentMainView() {
        const tasks = [];
        if (els.upcomingSingleTrack) {
            tasks.push(loadUpcomingMovies({ preserveIndex: true }));
        }
        if (els.mainSliderTrack) {
            tasks.push(refreshMainSlider());
        }
        if (els.movieContainer) {
            tasks.push(loadRecommendations());
        }
        if (els.musicChartGrid) {
            tasks.push(loadMusicChart());
        }
        await Promise.all(tasks);
    }

    // -------------------------
    // 취향 · 장르 · 구독 OTT 설정 관리
    // -------------------------

    async function loadPreferences() {
        try {
            const p = await apiFetch('/api/preferences');
            state.prefs = Object.assign(state.prefs, p);
            if (!state.sliderUserChosenOtt && (state.prefs.preferred_providers || []).length > 0) {
                const firstPrefOtt = state.prefs.preferred_providers.find((pid) => state.ottMapById[pid]);
                if (firstPrefOtt) {
                    state.sliderView = String(firstPrefOtt);
                    renderOttStrip();
                }
            }
            if (els.yearFromInput) els.yearFromInput.value = state.prefs.year_from || '';
            if (els.yearToInput) els.yearToInput.value = state.prefs.year_to || '';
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
        if (els.prefCountBadge) {
            els.prefCountBadge.textContent = activeCount > 0 ? `${activeCount}개 적용` : '기본';
        }
        if (!els.tasteSummaryContent) return;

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

    function syncDraftPrefsFromState() {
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
    }

    async function savePrefModal() {
        if (!state.draftPrefs) {
            syncDraftPrefsFromState();
        }
        const d = state.draftPrefs;
        d.min_rating = Number(els.prefMinRatingSelect.value || 0);
        d.year_from = els.prefYearFromInput.value.trim() || null;
        d.year_to = els.prefYearToInput.value.trim() || null;
        d.exclude_wishlist = els.prefExcludeWishlistCheck.checked;

        els.savePrefBtn.disabled = true;
        setAccountPrefAlert('');
        try {
            const saved = await apiFetch('/api/preferences', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(d),
            });
            state.prefs = Object.assign(state.prefs, saved);
            if (els.genreSelect) els.genreSelect.value = 'all';
            if (els.yearFromInput) els.yearFromInput.value = state.prefs.year_from || '';
            if (els.yearToInput) els.yearToInput.value = state.prefs.year_to || '';
            renderTasteSummaryBanner();
            syncDraftPrefsFromState();
            setAccountPrefAlert('추천 취향 및 구독 OTT 설정이 저장되어 추천 목록에 반영되었습니다.', 'success');
            if (els.movieContainer) {
                await switchMainView('recommend');
            }
        } catch (err) {
            setAccountPrefAlert(err.message || '취향 설정 저장 중 서버 통신 오류가 발생했습니다.', 'error');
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
            if (els.serverToggleBtn) {
                els.serverToggleBtn.classList.remove('offline');
                els.serverToggleBtn.classList.add('online');
            }
            const dc = data.datacenter || {};
            const usage = dc.api_usage || {};
            const bySvc = usage.by_service || {};
            const ms = dc.media_storage || {};
            const savingsPct = usage.savings_rate_pct || 0;

            if (els.serverStatusText) {
                els.serverStatusText.textContent = `Docker 연결됨 · API 캐시 절감 ${savingsPct}%`;
            }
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
            if (els.serverToggleBtn) {
                els.serverToggleBtn.classList.remove('online');
                els.serverToggleBtn.classList.add('offline');
            }
            if (els.serverStatusText) {
                els.serverStatusText.textContent = 'Docker 서버 연결 필요 (클릭하여 주소 설정)';
            }
            return false;
        }
    }

    async function loadGenres() {
        try {
            const genres = await apiFetch('/api/genres');
            state.genres = genres || [];
            state.genreMap = {};
            state.genres.forEach((g) => { state.genreMap[g.id] = g.name; });

            const current = els.genreSelect ? els.genreSelect.value : 'all';
            const upCurrent = els.upcomingGenreSelect ? els.upcomingGenreSelect.value : 'all';
            if (els.genreSelect) {
                els.genreSelect.innerHTML = '<option value="all">내 취향 설정 기준 (전체)</option>';
            }
            if (els.upcomingGenreSelect) {
                els.upcomingGenreSelect.innerHTML = '<option value="all">전체 장르 개봉예정작</option>';
            }

            state.genres.forEach((g) => {
                if (els.genreSelect) {
                    const opt1 = document.createElement('option');
                    opt1.value = g.id;
                    opt1.textContent = g.name;
                    els.genreSelect.appendChild(opt1);
                }

                if (els.upcomingGenreSelect) {
                    const opt2 = document.createElement('option');
                    opt2.value = g.id;
                    opt2.textContent = g.name;
                    els.upcomingGenreSelect.appendChild(opt2);
                }
            });
            if (els.genreSelect && current) els.genreSelect.value = current;
            if (els.upcomingGenreSelect && upCurrent) els.upcomingGenreSelect.value = upCurrent;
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
            const myRatingBadgeHtml = movie.user_rating
                ? `<span class="my-rating-badge">내 별점 ★ ${Number(movie.user_rating).toFixed(1)}</span>`
                : '';

            return `
                <article class="movie-card" data-movie-id="${movie.id}">
                    <div class="poster-wrap js-open-detail" data-id="${movie.id}" title="${escapeHtml(movie.title)} 상세 정보 및 별점 보기">
                        ${buildPosterHtml(movie)}
                        <span class="rank-badge">#${idx + 1}</span>
                        <span class="rating-badge" aria-label="평점 ${rating}">★ ${rating}</span>
                        ${myRatingBadgeHtml}
                        ${reasonsHtml ? `<div class="match-badges">${reasonsHtml}</div>` : ''}
                    </div>
                    <div class="card-body">
                        <h2 class="movie-title js-open-detail" data-id="${movie.id}">${escapeHtml(movie.title)}</h2>
                        <div class="movie-submeta">
                            <span>${escapeHtml(relDate)}</span>
                            ${genresHtml}
                        </div>
                        ${theatricalBoxHtml}
                        ${ottBadgesHtml ? `<div class="card-ott-row">${ottBadgesHtml}</div>` : ''}
                        <p class="movie-overview js-open-detail" data-id="${movie.id}" title="클릭하여 줄거리 전문·감독·출연진 보기">${escapeHtml(movie.overview || '줄거리 정보가 제공되지 않은 작품입니다.')}</p>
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
                        <button type="button" class="btn card-detail-btn js-open-detail" data-id="${movie.id}">
                            상세 정보 · 출연진 · 별점 남기기
                        </button>
                    </div>
                </article>
            `;
        }).join('');

        els.movieContainer.innerHTML = `<div class="movie-grid">${cardsHtml}</div>`;
    }

    async function loadRecommendations() {
        if (!els.movieContainer) return;
        if (els.resultsSummary) {
            els.resultsSummary.textContent = 'Docker 로컬 캐시 및 맞춤 추천 목록을 조회하는 중...';
        }
        const params = new URLSearchParams({
            genre_id: (els.genreSelect && els.genreSelect.value) || 'all',
            include_ost: (els.includeOstToggle && els.includeOstToggle.checked) ? 'true' : 'false',
            client_id: state.clientId,
            limit: '10',
            year_from: els.yearFromInput ? els.yearFromInput.value.trim() : '',
            year_to: els.yearToInput ? els.yearToInput.value.trim() : '',
        });

        try {
            const data = await apiFetch(`/api/recommendations?${params.toString()}`);
            state.movies = data.movies || [];
            updateCollectionCounts(data.watched_count || 0, data.wishlist_count || 0);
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

    function renderSliderMovies(movies) {
        if (!els.mainSliderTrack) return;
        if (!movies || movies.length === 0) {
            els.mainSliderTrack.innerHTML = `<div class="slider-empty-state">조건에 해당하는 슬라이드 영화가 없습니다.</div>`;
            return;
        }

        els.mainSliderTrack.innerHTML = movies.map((movie, idx) => {
            const rating = movie.vote_average && Number(movie.vote_average) > 0
                ? Number(movie.vote_average).toFixed(1)
                : '개봉전';
            const relDate = movie.kr_theatrical_date || movie.release_date || '';
            const relYear = relDate ? relDate.slice(0, 4) : '';
            const genreShort = (movie.genre_names || []).slice(0, 2).join(' · ');

            const reasonsHtml = (movie.match_reasons || []).slice(0, 2).map((r) => {
                const isDday = r.includes('D-') || r.includes('D-Day') || r.includes('상영중');
                return `<span class="match-chip ${isDday ? 'dday' : ''}">${escapeHtml(r)}</span>`;
            }).join('');

            const myRatingBadgeHtml = movie.user_rating
                ? `<span class="my-rating-badge">내 ★ ${Number(movie.user_rating).toFixed(1)}</span>`
                : '';

            let metaRowHtml = '';
            if (movie.kr_theatrical_date) {
                const bookingHtml = movie.theater_booking_url
                    ? `<a class="booking-link" href="${escapeHtml(movie.theater_booking_url)}" target="_blank" rel="noopener noreferrer">예매</a>`
                    : (movie.certification_label ? `<span class="cert-pill">${escapeHtml(movie.certification_label)}</span>` : '');
                metaRowHtml = `
                    <span class="slider-date-highlight">${escapeHtml(movie.kr_theatrical_date)}</span>
                    ${bookingHtml}
                `;
            } else {
                const firstOtt = (movie.ott_providers || [])[0];
                const ottTag = firstOtt ? `<span class="cert-pill">${escapeHtml(firstOtt.name)}</span>` : '';
                metaRowHtml = `
                    <span>${escapeHtml([relYear, genreShort].filter(Boolean).join(' · ') || '인기작')}</span>
                    ${ottTag}
                `;
            }

            const wishSaved = Boolean(movie.is_wishlisted);
            const isWatched = Boolean(movie.is_watched);
            const trailerBtnHtml = movie.youtube_id
                ? `<button type="button" class="btn-slider-act js-play-video" data-vid="${escapeHtml(movie.youtube_id)}" data-title="${escapeHtml(movie.youtube_title || (movie.title + ' 공식 예고편'))}">▶ 예고편</button>`
                : '';

            return `
                <article class="slider-movie-card" data-movie-id="${movie.id}">
                    <div class="poster-wrap js-open-detail" data-id="${movie.id}" title="${escapeHtml(movie.title)} 상세 정보 및 별점 보기">
                        ${buildPosterHtml(movie)}
                        <span class="rank-badge">#${idx + 1}</span>
                        <span class="rating-badge" aria-label="평점 ${rating}">★ ${rating}</span>
                        ${myRatingBadgeHtml}
                        ${reasonsHtml ? `<div class="match-badges">${reasonsHtml}</div>` : ''}
                    </div>
                    <div class="slider-card-body">
                        <h3 class="slider-movie-title js-open-detail" data-id="${movie.id}" title="${escapeHtml(movie.title)}">${escapeHtml(movie.title)}</h3>
                        <div class="slider-movie-meta">${metaRowHtml}</div>
                        <div class="slider-card-actions">
                            ${trailerBtnHtml}
                            <button type="button" class="btn-slider-act ${wishSaved ? 'saved' : ''} js-toggle-wishlist"
                                data-id="${movie.id}"
                                data-saved="${wishSaved ? '1' : '0'}"
                                data-title="${escapeHtml(movie.title)}"
                                data-poster="${escapeHtml(movie.poster_path || '')}"
                                data-release="${escapeHtml(relDate)}"
                                data-rating="${movie.vote_average || 0}">
                                ${wishSaved ? '담김' : '담기'}
                            </button>
                            <button type="button" class="btn-slider-act ${isWatched ? 'done' : ''} js-mark-watched"
                                data-id="${movie.id}"
                                data-watched="${isWatched ? '1' : '0'}"
                                data-title="${escapeHtml(movie.title)}"
                                data-poster="${escapeHtml(movie.poster_path || '')}">
                                ${isWatched ? '완료' : '시청'}
                            </button>
                        </div>
                    </div>
                </article>
            `;
        }).join('');
    }

    function buildUpcomingHeroImageHtml(movie) {
        if (movie.backdrop_path) {
            const fb = `https://image.tmdb.org/t/p/w1280${movie.backdrop_path}`;
            return `<img class="hero-slide-img" ${mediaImgAttrs(movie.backdrop_cache_url, fb)} alt="${escapeHtml(movie.title)}" loading="lazy">`;
        }
        if (movie.poster_path) {
            const fb = `https://image.tmdb.org/t/p/w780${movie.poster_path}`;
            return `<img class="hero-slide-img" ${mediaImgAttrs(movie.poster_large_cache_url || movie.poster_cache_url, fb)} alt="${escapeHtml(movie.title)}" loading="lazy">`;
        }
        return `<div class="hero-slide-fallback">${escapeHtml(movie.title)}</div>`;
    }

    function renderUpcomingSingleSlides(movies) {
        if (!els.upcomingSingleTrack) return;
        if (!movies || movies.length === 0) {
            els.upcomingSingleTrack.style.transform = 'translate3d(0, 0, 0)';
            els.upcomingSingleTrack.innerHTML = `<div class="slider-empty-state" style="color:#ffffff;">표시할 상영관 개봉예정작이 없습니다.</div>`;
            if (els.upcomingDotsWrap) els.upcomingDotsWrap.innerHTML = '';
            if (els.upcomingIndexCounter) els.upcomingIndexCounter.textContent = '0/0';
            return;
        }

        els.upcomingSingleTrack.innerHTML = movies.map((movie, idx) => {
            const relDate = movie.kr_theatrical_date || movie.release_date || '개봉일 미정';
            const dateLine = movie.d_day_label
                ? `${relDate} 개봉 · ${movie.d_day_label}`
                : `개봉예정일 ${relDate}`;

            return `
                <div class="single-upcoming-slide js-open-detail" data-id="${movie.id}"
                    role="group" aria-roledescription="slide" aria-label="${idx + 1} / ${movies.length}: ${escapeHtml(movie.title)}"
                    title="${escapeHtml(movie.title)} 상세 정보 보기">
                    ${buildUpcomingHeroImageHtml(movie)}
                    <div class="hero-slide-overlay">
                        <span class="hero-overlay-date">${escapeHtml(dateLine)}</span>
                        <h3 class="hero-overlay-title">${escapeHtml(movie.title)}</h3>
                    </div>
                </div>
            `;
        }).join('');

        if (els.upcomingDotsWrap) {
            els.upcomingDotsWrap.innerHTML = movies.map((m, idx) => `
                <button type="button" class="single-slider-dot ${idx === state.upcomingIndex ? 'active' : ''}"
                    role="tab" aria-selected="${idx === state.upcomingIndex}"
                    data-up-idx="${idx}" title="${escapeHtml(m.title)} (${idx + 1}번)"></button>
            `).join('');
        }
        applyUpcomingSlidePosition();
    }

    async function loadUpcomingMovies(options = {}) {
        if (!els.upcomingSingleTrack) return;
        const preserveIndex = Boolean(options && options.preserveIndex);
        if (els.upcomingSummaryText) {
            els.upcomingSummaryText.textContent = '대한민국 상영관 개봉예정작 및 극장 개봉일정을 불러오는 중...';
        }
        const exclCheck = els.upcomingExcludeWatchedCheck || els.ottExcludeWatchedCheck;
        const genreVal = els.upcomingGenreSelect ? (els.upcomingGenreSelect.value || 'all') : 'all';
        const params = new URLSearchParams({
            sort: state.upcomingSort,
            genre_id: genreVal,
            exclude_watched: exclCheck && exclCheck.checked ? 'true' : 'false',
            include_ost: 'false',
            limit: '20',
        });

        try {
            const data = await apiFetch(`/api/upcoming?${params.toString()}`);
            state.upcomingMovies = data.movies || [];
            if (!preserveIndex) {
                state.upcomingIndex = 0;
            }
            updateCollectionCounts(data.watched_count || 0, data.wishlist_count || 0);
            const sortLabel = state.upcomingSort === 'date' ? '개봉일 임박순 (D-Day)' : '기대작 인기순';
            if (els.upcomingSummaryText) {
                els.upcomingSummaryText.textContent = `${state.upcomingMovies.length}편 (${sortLabel} · 1장씩 2초 자동 롤링 · 기준일 ${data.today})`;
            }
            renderUpcomingSingleSlides(state.upcomingMovies);
            if (!upcomingAutoplayTimer && state.upcomingAutoplayEnabled) {
                restartUpcomingAutoplayTimer();
            }
            checkHealth();
        } catch (err) {
            if (els.upcomingSummaryText) {
                els.upcomingSummaryText.textContent = '상영관 개봉예정작 조회 실패';
            }
        }
    }

    async function loadOttPopular(providerId) {
        if (!els.mainSliderTrack) return;
        const ottName = state.ottMapById[providerId]?.name || 'OTT';
        if (els.sliderSummaryText) {
            els.sliderSummaryText.textContent = `${ottName} 한국 실시간 인기 TOP 10을 로컬 캐시에서 불러오는 중...`;
        }
        const exclChecked = els.ottExcludeWatchedCheck ? els.ottExcludeWatchedCheck.checked : true;
        const params = new URLSearchParams({
            provider_id: String(providerId),
            exclude_watched: exclChecked ? 'true' : 'false',
            include_ost: 'false',
            limit: '10',
        });
        try {
            const data = await apiFetch(`/api/ott/popular?${params.toString()}`);
            state.sliderMovies = data.movies || [];
            updateCollectionCounts(data.watched_count || 0, data.wishlist_count || 0);
            const modeNote = exclChecked ? '미시청 인기작' : '전체 인기 순위';
            if (els.sliderSummaryText) {
                els.sliderSummaryText.textContent = `${data.provider_name} 지금 인기 있는 영화 ${state.sliderMovies.length}편 (${modeNote} · 2초 자동 슬라이드)`;
            }
            renderSliderMovies(state.sliderMovies);
            if (!sliderAutoplayTimer && state.sliderAutoplayEnabled) {
                restartSliderAutoplayTimer();
            }
            checkHealth();
        } catch (err) {
            if (els.sliderSummaryText) {
                els.sliderSummaryText.textContent = `${ottName} 인기 목록 조회 실패`;
            }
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
            els.watchedSearchResults.innerHTML = '<p style="color:#be123c;">영화 검색에 실패했습니다.</p>';
        }
    }

    async function loadWatchedListRows() {
        els.watchedModalBody.innerHTML = '<p style="color:var(--text-secondary);">목록을 불러오는 중...</p>';
        try {
            const data = await apiFetch('/api/watched');
            const items = data.items || [];
            updateCollectionCounts(items.length, null);
            if (items.length === 0) {
                els.watchedModalBody.innerHTML = '<p style="color:var(--text-secondary);text-align:center;padding:24px 0;">아직 시청 완료로 등록한 영화가 없습니다.</p>';
                return;
            }
            els.watchedModalBody.innerHTML = items.map((item) => {
                const fb = item.poster_path ? `https://image.tmdb.org/t/p/w200${item.poster_path}` : '';
                const poster = item.poster_path ? `<img class="row-poster js-open-detail" data-id="${item.movie_id}" ${mediaImgAttrs(item.poster_small_cache_url, fb)} alt="">` : `<div class="row-poster"></div>`;
                const hasRating = item.user_rating !== null && item.user_rating !== undefined;
                const starsHtml = hasRating
                    ? `${renderHalfStarsHtml(item.user_rating, 14)} <strong style="color:#b45309;font-size:0.8rem;">${Number(item.user_rating).toFixed(1)}</strong>`
                    : `<span style="color:var(--text-muted);font-size:0.77rem;">별점 미등록</span>`;
                const visMode = state.currentUser ? (state.currentUser.review_visibility_mode || 'per_review') : 'guest';
                let visBadge = '';
                if (hasRating || item.review_comment) {
                    const effPublic = state.currentUser && (visMode === 'public_all' || (visMode === 'per_review' && item.is_public));
                    visBadge = `<span class="cert-pill" style="margin-left:6px;">${effPublic ? '공개' : '비공개'}</span>`;
                }
                const commentHtml = item.review_comment
                    ? `<div style="color:var(--text-secondary);font-size:0.79rem;">"${escapeHtml(item.review_comment)}"</div>`
                    : '';
                return `
                    <div class="movie-row-item">
                        ${poster}
                        <div class="row-info">
                            <div class="row-title js-open-detail" data-id="${item.movie_id}">${escapeHtml(item.movie_title || ('영화 #' + item.movie_id))}</div>
                            <div class="row-sub">${escapeHtml(item.release_date || '')}</div>
                            <div class="watched-review-snippet">
                                <div>${starsHtml}${visBadge}</div>
                                ${commentHtml}
                            </div>
                        </div>
                        <div class="row-actions">
                            <button type="button" class="btn-mini js-open-detail" data-id="${item.movie_id}">별점 · 한줄평</button>
                            <button type="button" class="btn-mini js-restore-watched" data-id="${item.movie_id}">시청 완료 해제</button>
                        </div>
                    </div>
                `;
            }).join('');
        } catch (err) {
            els.watchedModalBody.innerHTML = '<p style="color:#be123c;">목록을 불러오지 못했습니다.</p>';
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
            updateCollectionCounts(null, items.length);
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
            els.wishlistModalBody.innerHTML = '<p style="color:#be123c;">보고 싶은 영화 목록을 불러오지 못했습니다.</p>';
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
            els.wishSearchResults.innerHTML = '<p style="color:#be123c;">영화 검색에 실패했습니다.</p>';
        }
    }

    function openWishlistModal() {
        els.wishlistModal.classList.add('open');
        switchWishTab('list');
    }

    let standaloneYtPlayer = null;

    function destroyStandaloneYtPlayer() {
        if (standaloneYtPlayer) {
            try { standaloneYtPlayer.stopVideo(); } catch (e) {}
            try { standaloneYtPlayer.destroy(); } catch (e) {}
            standaloneYtPlayer = null;
        }
    }

    async function openVideoModal(videoId, title) {
        destroyStandaloneYtPlayer();
        els.videoModalTitle.textContent = title || '영상 재생';
        els.videoExternalLink.href = `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`;
        const originParam = (window.location && window.location.origin && window.location.origin !== 'null')
            ? `&origin=${encodeURIComponent(window.location.origin)}`
            : '';
        els.videoIframe.src = `https://www.youtube.com/embed/${encodeURIComponent(videoId)}?autoplay=1&rel=0&playsinline=1&cc_load_policy=0&iv_load_policy=3&enablejsapi=1${originParam}`;
        els.videoModal.classList.add('open');

        const apiReady = await ensureYouTubeIframeApi(4000);
        if (!els.videoModal.classList.contains('open')) return;
        if (apiReady && els.videoIframe && !standaloneYtPlayer) {
            standaloneYtPlayer = new window.YT.Player('videoIframe', {
                events: {
                    onReady: (ev) => disableYouTubePlayerCaptions(ev.target),
                    onApiChange: (ev) => disableYouTubePlayerCaptions(ev.target),
                    onStateChange: (ev) => {
                        if (ev.data === 1) disableYouTubePlayerCaptions(ev.target);
                    },
                },
            });
        }
    }

    function closeVideoModal() {
        destroyStandaloneYtPlayer();
        els.videoModal.classList.remove('open');
        els.videoIframe.src = '';
    }

    // -------------------------
    // 영화 상세 정보 · 출연진(상위 5명+전체보기) · 별 반개(0.5점) 리뷰 모달
    // -------------------------

    function buildCastCardsHtml(castList, expanded) {
        if (!castList || castList.length === 0) {
            return '<p style="color:var(--text-muted);font-size:0.85rem;">등록된 출연 배우 정보가 없습니다.</p>';
        }
        const visible = expanded ? castList : castList.slice(0, 5);
        return visible.map((actor) => {
            const initial = (actor.name || '?').slice(0, 1);
            const avatar = (actor.profile_cache_url || actor.profile_fallback_url)
                ? `<img class="cast-avatar" ${mediaImgAttrs(actor.profile_cache_url, actor.profile_fallback_url)} alt="${escapeHtml(actor.name)}" loading="lazy">`
                : `<span class="cast-avatar" aria-hidden="true">${escapeHtml(initial)}</span>`;
            if (actor.id) {
                return `
                    <button type="button" class="cast-card clickable js-open-person" data-person-id="${actor.id}" data-role="actor" title="${escapeHtml(actor.name)} 출연 필모그래피 보기">
                        ${avatar}
                        <div class="cast-info">
                            <div class="cast-name">${escapeHtml(actor.name)}</div>
                            <div class="cast-role">${escapeHtml(actor.character || '출연')}</div>
                        </div>
                    </button>
                `;
            }
            return `
                <div class="cast-card">
                    ${avatar}
                    <div class="cast-info">
                        <div class="cast-name" title="${escapeHtml(actor.name)}">${escapeHtml(actor.name)}</div>
                        <div class="cast-role" title="${escapeHtml(actor.character || '출연')}">${escapeHtml(actor.character || '출연')}</div>
                    </div>
                </div>
            `;
        }).join('');
    }

    function buildProductionCompaniesHtml(companies) {
        if (!companies || companies.length === 0) return '';
        const chips = companies.map((c) => {
            const logoImg = (c.logo_cache_url || c.logo_fallback_url)
                ? `<span class="company-logo-plate"><img ${mediaImgAttrs(c.logo_cache_url, c.logo_fallback_url)} alt="" loading="lazy"></span>`
                : '';
            const tagLabel = c.has_official_homepage ? '공식 페이지 ↗' : '제작사 정보 ↗';
            const tagCls = c.has_official_homepage ? 'official' : '';
            const tip = c.has_official_homepage
                ? `${c.name} 공식 홈페이지로 이동`
                : `${c.name} (TMDB 공식 홈페이지 미등록 · TMDB 제작사 정보 페이지로 이동)`;
            return `
                <a class="company-link-chip"
                   href="${escapeHtml(c.link_url)}"
                   target="_blank"
                   rel="noopener noreferrer"
                   title="${escapeHtml(tip)}">
                    ${logoImg}
                    <span>${escapeHtml(c.name)}</span>
                    <span class="company-link-tag ${tagCls}">${tagLabel}</span>
                </a>
            `;
        }).join('');
        return `
            <div class="detail-companies-row">
                <strong>제작사:</strong>
                ${chips}
            </div>
        `;
    }

    function buildPublicReviewsHtml(pubData) {
        const list = (pubData && pubData.reviews) || [];
        if (list.length === 0) {
            return '<p style="color:var(--text-muted);font-size:0.84rem;">아직 공개로 등록된 회원 한줄평이 없습니다. 첫 한줄평을 남겨 보세요.</p>';
        }
        return list.map((rev) => {
            const stars = rev.user_rating ? `${renderHalfStarsHtml(rev.user_rating, 14)} <span style="color:#b45309;font-size:0.8rem;font-weight:700;">${Number(rev.user_rating).toFixed(1)}</span>` : '';
            const mineTag = rev.is_mine ? '<span class="account-badge ok" style="margin-left:4px;">내 리뷰</span>' : '';
            const dateStr = rev.reviewed_at ? String(rev.reviewed_at).slice(0, 10) : '';
            const comment = rev.review_comment
                ? `<div class="public-review-comment">${escapeHtml(rev.review_comment)}</div>`
                : '';
            return `
                <div class="public-review-card">
                    <div class="public-review-top">
                        <span class="public-review-author">${escapeHtml(rev.display_name)}${mineTag} ${stars}</span>
                        <span class="public-review-date">${escapeHtml(dateStr)}</span>
                    </div>
                    ${comment}
                </div>
            `;
        }).join('');
    }

    function updateInteractiveHalfStars() {
        const pickerEl = document.getElementById('halfStarPicker');
        const scoreEl = document.getElementById('halfStarScoreLabel');
        if (!pickerEl || !scoreEl) return;

        const displayVal = state.hoverRating !== null ? state.hoverRating : state.draftRating;
        const val = Number(displayVal || 0);
        pickerEl.querySelectorAll('.picker-star').forEach((starEl) => {
            const idx = Number(starEl.dataset.star);
            const fg = starEl.querySelector('.star-fg');
            fg.classList.remove('full', 'half', 'empty');
            if (val >= idx) fg.classList.add('full');
            else if (val >= idx - 0.5) fg.classList.add('half');
            else fg.classList.add('empty');
        });

        if (displayVal && Number(displayVal) > 0) {
            scoreEl.textContent = `★ ${Number(displayVal).toFixed(1)} / 5.0`;
        } else {
            scoreEl.textContent = '별점 미선택';
        }
    }

    function renderDetailModalContent() {
        const detail = state.activeDetail;
        if (!detail || !detail.movie) return;

        const m = detail.movie;
        const myRev = detail.my_review || {};
        const pubData = detail.public_reviews || { reviews: [], total_count: 0 };
        const visMode = state.currentUser
            ? (state.currentUser.review_visibility_mode || detail.account_visibility_mode || 'per_review')
            : 'guest_local';

        els.detailModalTitle.textContent = m.title || '영화 상세 정보';

        const fbPoster = m.poster_path ? `https://image.tmdb.org/t/p/w500${m.poster_path}` : '';
        const posterHtml = (m.poster_cache_url || fbPoster)
            ? `<img class="detail-poster" ${mediaImgAttrs(m.poster_cache_url, fbPoster)} alt="${escapeHtml(m.title)} 포스터">`
            : `<div class="detail-poster"></div>`;

        const origTitleHtml = (m.original_title && m.original_title !== m.title)
            ? `<div class="detail-orig-title">${escapeHtml(m.original_title)}</div>`
            : '';
        const taglineHtml = m.tagline ? `<div class="detail-tagline">"${escapeHtml(m.tagline)}"</div>` : '';

        const facts = [];
        if (m.vote_average && Number(m.vote_average) > 0) {
            facts.push(`<span class="detail-fact-pill gold">TMDB ★ ${Number(m.vote_average).toFixed(1)}</span>`);
        }
        if (m.runtime_label) {
            facts.push(`<span class="detail-fact-pill">러닝타임 ${escapeHtml(m.runtime_label)}</span>`);
        }
        if (m.kr_theatrical_date) {
            const dTag = m.d_day_label ? ` (${m.d_day_label})` : '';
            facts.push(`<span class="detail-fact-pill">한국 상영관 ${escapeHtml(m.kr_theatrical_date + dTag)}</span>`);
        } else if (m.release_date) {
            facts.push(`<span class="detail-fact-pill">개봉 ${escapeHtml(m.release_date)}</span>`);
        }
        if (m.certification_label) {
            facts.push(`<span class="detail-fact-pill">${escapeHtml(m.certification_label)}</span>`);
        }
        if ((m.countries || []).length > 0) {
            facts.push(`<span class="detail-fact-pill">${escapeHtml(m.countries.slice(0, 2).join(' · '))}</span>`);
        }

        const genresHtml = (m.genre_names || [])
            .map((g) => `<span class="genre-tag">${escapeHtml(g)}</span>`)
            .join('');

        const ottBadgesHtml = (m.ott_providers || []).map((o) => {
            const fbLogo = o.logo_path ? `https://image.tmdb.org/t/p/w92${o.logo_path}` : '';
            const imgTag = (o.logo_cache_url || fbLogo) ? `<img ${mediaImgAttrs(o.logo_cache_url, fbLogo)} alt="">` : '';
            return `<span class="ott-mini-badge">${imgTag}${escapeHtml(o.name)}</span>`;
        }).join('');

        const directors = m.directors || [];
        const directorHtml = directors.length > 0
            ? `
                <div class="detail-director-row">
                    <strong>감독:</strong>
                    ${directors.map((d) => {
                        const img = (d.profile_cache_url || d.profile_fallback_url)
                            ? `<img ${mediaImgAttrs(d.profile_cache_url, d.profile_fallback_url)} alt="">`
                            : '';
                        if (d.id) {
                            return `<button type="button" class="director-chip clickable js-open-person" data-person-id="${d.id}" data-role="director" title="${escapeHtml(d.name)} 연출 필모그래피 보기">${img}<span>${escapeHtml(d.name)}</span></button>`;
                        }
                        return `<span class="director-chip">${img}${escapeHtml(d.name)}</span>`;
                    }).join('')}
                </div>
            `
            : '';

        const companiesHtml = buildProductionCompaniesHtml(m.production_companies || []);

        const trailerBtnHtml = m.youtube_id
            ? `<button type="button" class="btn btn-primary js-detail-play-trailer" data-vid="${escapeHtml(m.youtube_id)}" data-title="${escapeHtml(m.youtube_title || (m.title + ' 공식 예고편'))}">공식 예고편 재생</button>`
            : '';
        const wishBtnHtml = `
            <button type="button" id="detailWishlistBtn" class="btn ${m.is_wishlisted ? 'btn-accent-outline' : ''}">
                ${m.is_wishlisted ? '보고 싶은 영화 담김' : '+ 보고 싶은 영화'}
            </button>
        `;
        const bookingLinkHtml = m.theater_booking_url
            ? `<a class="btn" style="text-decoration:none;" href="${escapeHtml(m.theater_booking_url)}" target="_blank" rel="noopener noreferrer">상영시간표 · 예매 검색</a>`
            : '';

        const castAll = m.cast || [];
        const hasMoreCast = castAll.length > 5;
        const toggleCastBtnHtml = hasMoreCast
            ? `<button type="button" id="toggleAllCastBtn" class="btn-mini">${state.detailCastExpanded ? '상위 5명만 접기' : `전체 출연진 보기 (총 ${castAll.length}명)`}</button>`
            : `<span style="font-size:0.78rem;color:var(--text-muted);">${castAll.length > 0 ? `출연 ${castAll.length}명` : ''}</span>`;

        // 별 반개 5성 피커 마크업
        const pickerStars = [];
        for (let i = 1; i <= 5; i += 1) {
            const leftVal = (i - 0.5).toFixed(1);
            const rightVal = i.toFixed(1);
            pickerStars.push(`
                <span class="picker-star" data-star="${i}">
                    <svg class="star-bg" viewBox="0 0 24 24"><polygon points="${STAR_POLYGON_POINTS}"></polygon></svg>
                    <svg class="star-fg empty" viewBox="0 0 24 24"><polygon points="${STAR_POLYGON_POINTS}"></polygon></svg>
                    <button type="button" class="star-hit left" data-val="${leftVal}" title="${leftVal}점 (별 반개)" aria-label="${leftVal}점"></button>
                    <button type="button" class="star-hit right" data-val="${rightVal}" title="${rightVal}점" aria-label="${rightVal}점"></button>
                </span>
            `);
        }

        let policyNoteText = '';
        let checkboxDisabledAttr = '';
        if (!state.currentUser) {
            policyNoteText = '비로그인 상태에서는 내 브라우저에만 비공개 저장됩니다. 로그인 후 계정 관리에서 공개(일괄/개별/비공개)를 선택할 수 있습니다.';
            checkboxDisabledAttr = 'disabled';
        } else if (visMode === 'public_all') {
            policyNoteText = '현재 내 계정 설정이 [일괄 공개]이므로 저장된 리뷰가 자동 공개됩니다. (상단 계정 관리에서 변경 가능)';
        } else if (visMode === 'private_all') {
            policyNoteText = '현재 내 계정 설정이 [일괄 비공개]이므로 개별 체크와 무관하게 나에게만 보입니다. (상단 계정 관리에서 변경 가능)';
        } else {
            policyNoteText = '현재 내 계정 설정이 [개별 선택]이므로 위 체크 여부에 따라 이 영화 리뷰의 공개/비공개가 적용됩니다.';
        }

        const avgSummaryHtml = pubData.average_rating
            ? `<span class="detail-fact-pill gold">회원 평균 ★ ${Number(pubData.average_rating).toFixed(2)} (${pubData.rated_count}명)</span>`
            : `<span style="font-size:0.78rem;color:var(--text-muted);">공개 리뷰 ${pubData.total_count || 0}건</span>`;

        els.detailModalBody.innerHTML = `
            <div class="detail-hero">
                ${posterHtml}
                <div class="detail-meta-col">
                    <div>
                        <h3 class="detail-title-main">${escapeHtml(m.title)}</h3>
                        ${origTitleHtml}
                    </div>
                    ${taglineHtml}
                    <div class="detail-facts-row">${facts.join('')}</div>
                    <div class="movie-submeta">${genresHtml}</div>
                    ${ottBadgesHtml ? `<div class="card-ott-row">${ottBadgesHtml}</div>` : ''}
                    ${directorHtml}
                    ${companiesHtml}
                    <div class="detail-overview-full">${escapeHtml(m.overview_full || m.overview || '상세 줄거리 정보가 아직 등록되지 않았습니다.')}</div>
                    <div class="detail-actions-row">
                        ${trailerBtnHtml}
                        ${wishBtnHtml}
                        ${bookingLinkHtml}
                    </div>
                </div>
            </div>

            <section class="detail-section" aria-label="출연 배우 정보">
                <div class="detail-section-header">
                    <h3>주요 출연 배우 ${hasMoreCast && !state.detailCastExpanded ? '(상위 5명 · 클릭 시 필모그래피)' : '(클릭 시 필모그래피)'}</h3>
                    ${toggleCastBtnHtml}
                </div>
                <div id="detailCastGrid" class="cast-grid">
                    ${buildCastCardsHtml(castAll, state.detailCastExpanded)}
                </div>
            </section>

            <section class="detail-section review-editor-box" aria-label="내 별점 및 한줄평 작성">
                <div class="detail-section-header">
                    <h3>내 별점(0.5점 단위) · 한줄평 기록</h3>
                    <span class="cert-pill">${myRev.is_watched ? '시청 완료 기록됨' : '저장 시 시청 완료로 자동 등록'}</span>
                </div>
                <div class="half-star-picker-row">
                    <div id="halfStarPicker" class="half-star-picker" role="group" aria-label="0.5점 단위 별점 선택">
                        ${pickerStars.join('')}
                    </div>
                    <span id="halfStarScoreLabel" class="picker-score-text">별점 미선택</span>
                    <button type="button" id="clearHalfStarBtn" class="btn-mini">별점 초기화</button>
                </div>
                <textarea
                    id="detailReviewComment"
                    class="field-control review-textarea"
                    maxlength="300"
                    placeholder="한줄평이나 감상 메모를 남겨보세요 (최대 300자 · 4.5~5.0점을 준 영화의 장르는 맞춤 추천 점수에 더 강하게 반영됩니다)"
                >${escapeHtml(myRev.review_comment || '')}</textarea>
                <div class="review-editor-footer">
                    <div style="display:flex;flex-direction:column;gap:4px;">
                        <label class="ost-toggle" style="cursor:pointer;">
                            <input type="checkbox" id="detailReviewPublicCheck" ${myRev.is_public ? 'checked' : ''} ${checkboxDisabledAttr}>
                            <span>이 별점·한줄평을 다른 사용자에게 공개</span>
                        </label>
                        <span class="review-policy-note">${escapeHtml(policyNoteText)}</span>
                    </div>
                    <button type="button" id="saveDetailReviewBtn" class="btn btn-primary">별점 · 한줄평 저장</button>
                </div>
                <div id="detailReviewAlert" class="auth-alert" role="alert"></div>
            </section>

            <section class="detail-section" aria-label="회원 공개 별점 및 한줄평">
                <div class="detail-section-header">
                    <h3>회원 별점 · 한줄평</h3>
                    ${avgSummaryHtml}
                </div>
                <div id="detailPublicReviewsList" class="public-reviews-list">
                    ${buildPublicReviewsHtml(pubData)}
                </div>
            </section>
        `;

        updateInteractiveHalfStars();
        bindDetailModalInnerEvents();
    }

    function bindDetailModalInnerEvents() {
        const detail = state.activeDetail;
        if (!detail || !detail.movie) return;
        const m = detail.movie;

        const trailerBtn = els.detailModalBody.querySelector('.js-detail-play-trailer');
        if (trailerBtn) {
            trailerBtn.addEventListener('click', () => {
                openVideoModal(trailerBtn.dataset.vid, trailerBtn.dataset.title);
            });
        }

        const wishBtn = document.getElementById('detailWishlistBtn');
        if (wishBtn) {
            wishBtn.addEventListener('click', async () => {
                try {
                    if (m.is_wishlisted) {
                        await apiFetch(`/api/wishlist/${m.id}`, { method: 'DELETE' });
                        m.is_wishlisted = false;
                    } else {
                        await apiFetch('/api/wishlist', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                movie_id: m.id,
                                title: m.title,
                                poster_path: m.poster_path,
                                release_date: m.kr_theatrical_date || m.release_date || '',
                                vote_average: m.vote_average || 0,
                            }),
                        });
                        m.is_wishlisted = true;
                    }
                    renderDetailModalContent();
                    await refreshCurrentMainView();
                } catch (err) {
                    alert('보고 싶은 영화 처리에 실패했습니다.');
                }
            });
        }

        const toggleCastBtn = document.getElementById('toggleAllCastBtn');
        if (toggleCastBtn) {
            toggleCastBtn.addEventListener('click', () => {
                state.detailCastExpanded = !state.detailCastExpanded;
                const castGrid = document.getElementById('detailCastGrid');
                if (castGrid) {
                    castGrid.innerHTML = buildCastCardsHtml(m.cast || [], state.detailCastExpanded);
                }
                toggleCastBtn.textContent = state.detailCastExpanded
                    ? '상위 5명만 접기'
                    : `전체 출연진 보기 (총 ${(m.cast || []).length}명)`;
            });
        }

        const pickerEl = document.getElementById('halfStarPicker');
        if (pickerEl) {
            pickerEl.querySelectorAll('.star-hit').forEach((hitBtn) => {
                hitBtn.addEventListener('mouseenter', () => {
                    state.hoverRating = Number(hitBtn.dataset.val);
                    updateInteractiveHalfStars();
                });
                hitBtn.addEventListener('click', () => {
                    const clickedVal = Number(hitBtn.dataset.val);
                    state.draftRating = state.draftRating === clickedVal ? null : clickedVal;
                    state.hoverRating = null;
                    updateInteractiveHalfStars();
                });
            });
            pickerEl.addEventListener('mouseleave', () => {
                state.hoverRating = null;
                updateInteractiveHalfStars();
            });
        }

        const clearStarBtn = document.getElementById('clearHalfStarBtn');
        if (clearStarBtn) {
            clearStarBtn.addEventListener('click', () => {
                state.draftRating = null;
                state.hoverRating = null;
                updateInteractiveHalfStars();
            });
        }

        const saveBtn = document.getElementById('saveDetailReviewBtn');
        if (saveBtn) {
            saveBtn.addEventListener('click', async () => {
                const commentInput = document.getElementById('detailReviewComment');
                const pubCheck = document.getElementById('detailReviewPublicCheck');
                const alertEl = document.getElementById('detailReviewAlert');

                saveBtn.disabled = true;
                try {
                    const res = await apiFetch(`/api/watched/${m.id}/review`, {
                        method: 'PUT',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            user_rating: state.draftRating,
                            review_comment: commentInput ? commentInput.value.trim() : '',
                            is_public: pubCheck ? pubCheck.checked : false,
                            title: m.title,
                            poster_path: m.poster_path,
                        }),
                    });

                    detail.my_review = res.review;
                    detail.movie.is_watched = true;
                    detail.movie.is_wishlisted = false;
                    detail.public_reviews = res.public_reviews;
                    updateCollectionCounts(res.watched_count, res.wishlist_count);

                    const pubListEl = document.getElementById('detailPublicReviewsList');
                    if (pubListEl) {
                        pubListEl.innerHTML = buildPublicReviewsHtml(res.public_reviews);
                    }
                    if (alertEl) {
                        alertEl.className = 'auth-alert success';
                        alertEl.textContent = res.message || '별점 및 한줄평이 저장되었습니다.';
                    }

                    if (els.watchedModal.classList.contains('open')) {
                        await loadWatchedListRows();
                    }
                    await loadPreferences();
                    await refreshCurrentMainView();
                } catch (err) {
                    if (alertEl) {
                        alertEl.className = 'auth-alert error';
                        alertEl.textContent = err.message || '별점·한줄평 저장에 실패했습니다.';
                    }
                } finally {
                    saveBtn.disabled = false;
                }
            });
        }
    }

    async function openMovieDetailModal(movieId, fromPerson = null) {
        if (!movieId) return;
        state.returnToPerson = fromPerson;
        els.backToPersonBtn.style.display = fromPerson ? 'inline-flex' : 'none';
        state.detailCastExpanded = false;
        state.hoverRating = null;
        els.detailModalTitle.textContent = '영화 상세 정보';
        els.detailModalBody.innerHTML = '<p style="color:var(--text-secondary);padding:24px 0;text-align:center;">줄거리 전문·감독·제작사·출연진 정보를 불러오는 중...</p>';
        els.movieDetailModal.classList.add('open');

        try {
            const data = await apiFetch(`/api/movies/${encodeURIComponent(movieId)}/detail`);
            state.activeDetail = data;
            state.draftRating = (data.my_review && data.my_review.user_rating !== null && data.my_review.user_rating !== undefined)
                ? Number(data.my_review.user_rating)
                : null;
            renderDetailModalContent();
            checkHealth();
        } catch (err) {
            els.detailModalBody.innerHTML = `<p style="color:#be123c;padding:24px 0;text-align:center;">${escapeHtml(err.message || '영화 상세 정보를 불러오지 못했습니다.')}</p>`;
        }
    }

    // -------------------------
    // 감독 · 출연 배우 필모그래피 조회 모달
    // -------------------------

    function renderPersonFilmographyContent() {
        const data = state.activePersonData;
        if (!data || !data.person) return;

        const p = data.person;
        els.personModalTitle.textContent = `${p.name} 필모그래피`;

        const initial = (p.name || '?').slice(0, 1);
        const avatarHtml = (p.profile_cache_url || p.profile_fallback_url)
            ? `<img class="person-avatar-lg" ${mediaImgAttrs(p.profile_cache_url, p.profile_fallback_url)} alt="${escapeHtml(p.name)}">`
            : `<span class="person-avatar-lg" aria-hidden="true">${escapeHtml(initial)}</span>`;

        const subFacts = [];
        if (p.department_label) subFacts.push(`<span>분야: ${escapeHtml(p.department_label)}</span>`);
        if (p.birthday) subFacts.push(`<span>출생: ${escapeHtml(p.birthday)}</span>`);
        if (p.place_of_birth) subFacts.push(`<span>${escapeHtml(p.place_of_birth)}</span>`);

        const officialHpHtml = p.homepage
            ? `<a class="company-link-chip" href="${escapeHtml(p.homepage)}" target="_blank" rel="noopener noreferrer"><span>인물 공식 페이지</span><span class="company-link-tag official">이동 ↗</span></a>`
            : '';

        const dirList = data.directed || [];
        const actList = data.acted || [];
        const isDirTab = state.personActiveTab === 'directed';
        const activeItems = isDirTab ? dirList : actList;

        const rowsHtml = activeItems.length === 0
            ? `<p style="color:var(--text-muted);text-align:center;padding:24px 0;">해당 분야에 등록된 영화가 없습니다.</p>`
            : activeItems.map((m) => {
                const fb = m.poster_path ? `https://image.tmdb.org/t/p/w200${m.poster_path}` : '';
                const poster = m.poster_path
                    ? `<img class="row-poster js-person-open-movie" data-id="${m.id}" style="cursor:pointer;" ${mediaImgAttrs(m.poster_small_cache_url, fb)} alt="" loading="lazy">`
                    : `<div class="row-poster"></div>`;
                const yearStr = m.release_date ? m.release_date.slice(0, 4) : '연도 미상';
                const tmdbStar = m.vote_average && Number(m.vote_average) > 0 ? `TMDB ★ ${Number(m.vote_average).toFixed(1)}` : '';
                const roleStr = m.role ? (isDirTab ? '감독' : `배역: ${m.role}`) : '';
                const genreStr = (m.genre_names || []).slice(0, 3).join(', ');
                const subLine = [yearStr, roleStr, genreStr, tmdbStar].filter(Boolean).join(' · ');

                let statusBadge = '';
                if (m.user_rating) {
                    statusBadge = `<span class="account-badge ok">내 별점 ★ ${Number(m.user_rating).toFixed(1)}</span>`;
                } else if (m.is_watched) {
                    statusBadge = `<span class="tag-status">시청 완료</span>`;
                }

                const wishBtn = !m.is_watched
                    ? `<button type="button" class="btn-mini js-person-toggle-wish" data-id="${m.id}" data-saved="${m.is_wishlisted ? '1' : '0'}" data-title="${escapeHtml(m.title)}" data-poster="${escapeHtml(m.poster_path || '')}" data-release="${escapeHtml(m.release_date || '')}" data-rating="${m.vote_average || 0}">${m.is_wishlisted ? '담김' : '+ 보고싶은'}</button>`
                    : '';

                return `
                    <div class="movie-row-item">
                        ${poster}
                        <div class="row-info">
                            <div class="row-title js-person-open-movie" data-id="${m.id}" style="cursor:pointer;">${escapeHtml(m.title)}</div>
                            <div class="row-sub">${escapeHtml(subLine)}</div>
                            ${statusBadge ? `<div style="margin-top:4px;">${statusBadge}</div>` : ''}
                        </div>
                        <div class="row-actions">
                            ${wishBtn}
                            <button type="button" class="btn-mini js-person-open-movie" data-id="${m.id}">상세 · 별점</button>
                        </div>
                    </div>
                `;
            }).join('');

        els.personModalBody.innerHTML = `
            <div class="person-header-box">
                ${avatarHtml}
                <div class="person-meta-info">
                    <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
                        <h3 class="person-name-title">${escapeHtml(p.name)}</h3>
                        ${officialHpHtml}
                    </div>
                    <div class="person-sub-facts">${subFacts.join(' · ')}</div>
                </div>
            </div>

            <div class="person-controls-bar">
                <div class="chip-grid" role="tablist" aria-label="연출작 및 출연작 탭">
                    ${dirList.length > 0 ? `<button type="button" class="chip js-person-tab ${isDirTab ? 'active' : ''}" data-tab="directed">연출작 (${dirList.length}편)</button>` : ''}
                    ${actList.length > 0 ? `<button type="button" class="chip js-person-tab ${!isDirTab ? 'active' : ''}" data-tab="acted">출연작 (${actList.length}편)</button>` : ''}
                </div>
                <div class="chip-grid" role="group" aria-label="필모그래피 정렬">
                    <button type="button" class="chip js-person-sort ${state.personSort === 'popularity' ? 'active' : ''}" data-sort="popularity">대표 인기작순</button>
                    <button type="button" class="chip js-person-sort ${state.personSort === 'latest' ? 'active' : ''}" data-sort="latest">최신 개봉순</button>
                </div>
            </div>

            <div class="filmography-list">
                ${rowsHtml}
            </div>
        `;
    }

    async function openPersonFilmographyModal(personId, roleHint = '', sortOverride = null, tabOverride = null) {
        if (!personId) return;
        state.personSort = sortOverride || 'popularity';
        els.movieDetailModal.classList.remove('open');
        els.personModalTitle.textContent = '필모그래피 조회';
        els.personModalBody.innerHTML = '<p style="color:var(--text-secondary);padding:24px 0;text-align:center;">연출 · 출연 작품 목록을 불러오는 중...</p>';
        els.personFilmographyModal.classList.add('open');

        try {
            const params = new URLSearchParams({
                role: roleHint || '',
                sort: state.personSort,
            });
            const data = await apiFetch(`/api/people/${encodeURIComponent(personId)}/filmography?${params.toString()}`);
            state.activePersonData = data;
            state.personActiveTab = tabOverride || data.default_tab || 'acted';
            renderPersonFilmographyContent();
            checkHealth();
        } catch (err) {
            els.personModalBody.innerHTML = `<p style="color:#be123c;padding:24px 0;text-align:center;">${escapeHtml(err.message || '필모그래피를 불러오지 못했습니다.')}</p>`;
        }
    }

    // -------------------------
    // 국내 · 해외 공식 음악 순위 및 8대 음원 플랫폼 아이콘 전용 바로가기
    // -------------------------

    const MUSIC_PLATFORM_SVGS = {
        melon: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="13" r="6.3" stroke="currentColor" stroke-width="2.5" fill="none"/><circle cx="17.8" cy="6.2" r="2.3" fill="currentColor"/></svg>',
        genie: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9.2 17.6a2.6 2.6 0 1 1-2.6-2.6c.88 0 1.65.44 2.12 1.1V6.6L16.8 4.5v9.1a2.6 2.6 0 1 1-2-2.52V7.2l-3.8.98v9.42z" fill="currentColor"/></svg>',
        flo: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="10" width="2.6" height="7" rx="1.3" fill="currentColor"/><rect x="8.5" y="5" width="2.6" height="14" rx="1.3" fill="currentColor"/><rect x="13" y="8" width="2.6" height="10" rx="1.3" fill="currentColor"/><rect x="17.5" y="11" width="2.5" height="5" rx="1.25" fill="currentColor"/></svg>',
        bugs: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="14.2" r="5" fill="currentColor"/><path d="M9.5 9.4L6.8 5.4M14.5 9.4L17.2 5.4" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
        vibe: '<svg viewBox="0 0 24 24" aria-hidden="true"><polyline points="3 12 6.8 12 9.4 6.2 13.4 17.8 16.4 10 18.4 12 21 12" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/></svg>',
        youtube_music: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="8.4" fill="none" stroke="currentColor" stroke-width="2"/><polygon points="10 8.5 16.2 12 10 15.5" fill="currentColor"/></svg>',
        spotify: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9.4c3.8-1.2 8.2-1 12 .7M7 13c3.1-.9 6.6-.7 9.8.6M8.2 16.3c2.3-.6 5-.5 7.3.4" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
        apple_music: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 18a2.4 2.4 0 1 1-2.4-2.4c.6 0 1.15.22 1.57.58V7.2l9.83-2.1v10.5a2.4 2.4 0 1 1-1.6-2.26V7.7L9.8 9.1V18z" fill="currentColor"/></svg>',
    };

    function buildMusicPlatformIconsHtml(platformLinks) {
        const links = Array.isArray(platformLinks) ? platformLinks : [];
        return links.map((pf) => {
            const svg = MUSIC_PLATFORM_SVGS[pf.id] || MUSIC_PLATFORM_SVGS.youtube_music;
            const tooltip = pf.note ? `${pf.name}에서 검색 (${pf.note})` : `${pf.name}에서 검색`;
            return `<a class="music-platform-icon-link pf-${escapeHtml(pf.id)}" href="${escapeHtml(pf.url)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(tooltip)}" aria-label="${escapeHtml(tooltip)}">${svg}</a>`;
        }).join('');
    }

    function formatKoreanBilingualHeadlineHtml(item) {
        const koPart = (item.display_ko_part || `${item.artist_name || ''} - ${item.title || ''}`).trim();
        const enPart = item.is_korean ? String(item.display_en_part || '').trim() : '';
        if (!enPart) {
            return escapeHtml(koPart);
        }
        return `${escapeHtml(koPart)}<span class="music-bilingual-sep" aria-hidden="true"> | </span><span class="music-bilingual-en">${escapeHtml(enPart)}</span>`;
    }

    function stripAlbumFormatSuffix(name) {
        const s = String(name || '').trim();
        if (!s) return '';
        return s.replace(/\s+-\s+(?:Single|EP)\s*$/i, '').trim() || s;
    }

    function formatKoreanBilingualSingleFieldHtml(koVal, enVal, isKorean) {
        const ko = String(koVal || '').trim();
        const en = isKorean ? String(enVal || '').trim() : '';
        if (!en || !ko || en.toLowerCase() === ko.toLowerCase()) {
            return escapeHtml(ko);
        }
        return `${escapeHtml(ko)}<span class="music-bilingual-sep" aria-hidden="true"> | </span><span class="music-bilingual-en">${escapeHtml(en)}</span>`;
    }

    function buildMusicTrackRowHtml(item, showRank = true) {
        const rankNum = Number(item.rank || 0);
        const rankClass = rankNum > 0 && rankNum <= 3 ? 'music-rank-num top-rank' : 'music-rank-num';
        const rankHtml = showRank
            ? `<span class="${rankClass}">${rankNum || '-'}</span>`
            : `<span class="music-rank-num">♪</span>`;

        const hasImg = Boolean(item.artwork_cache_url || item.artwork_remote_url);
        const artworkInner = hasImg
            ? `<img class="music-artwork-img" ${mediaImgAttrs(item.artwork_cache_url, item.artwork_remote_url)} alt="${escapeHtml(item.title)} 앨범 커버" loading="lazy">`
            : `<span style="display:flex;width:100%;height:100%;align-items:center;justify-content:center;font-size:1.1rem;color:var(--text-muted);" aria-hidden="true">♪</span>`;

        const ytAttr = escapeHtml(item.youtube_video_id || item.play_youtube_id || '');
        const previewAttr = escapeHtml(item.preview_url || '');
        const tkeyAttr = escapeHtml(item.track_key || '');
        const playLabel = (item.display_headline || `${item.artist_name} - ${item.title}`).trim();
        const headlineHtml = formatKoreanBilingualHeadlineHtml(item);

        const yearHtml = item.release_year
            ? `<span class="music-meta-year">${escapeHtml(String(item.release_year))}</span>`
            : '';
        const albumHtml = item.album_name
            ? formatKoreanBilingualSingleFieldHtml(stripAlbumFormatSuffix(item.album_name), stripAlbumFormatSuffix(item.album_name_en), Boolean(item.is_korean))
            : '';
        const genreLabel = (item.genre_display || item.genre || '').trim();
        const genreHtml = genreLabel && genreLabel !== 'Music'
            ? `<span class="music-meta-genre">${escapeHtml(genreLabel)}</span>`
            : '';
        const movieBtnHtml = item.movie_id
            ? `<button type="button" class="music-meta-movie-btn js-music-open-movie" data-movie-id="${item.movie_id}" title="영화 상세 정보 보기">영화: ${escapeHtml(item.movie_title || '상세')}</button>`
            : '';

        return `
            <article class="music-track-row" data-track-key="${tkeyAttr}">
                ${rankHtml}
                <button type="button" class="music-artwork-btn js-play-music-track"
                    data-track-key="${tkeyAttr}" data-yt-id="${ytAttr}" data-preview-url="${previewAttr}"
                    data-label="${escapeHtml(playLabel)}" aria-label="${escapeHtml(playLabel)} 재생">
                    ${artworkInner}
                    <span class="music-play-overlay" aria-hidden="true">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><polygon points="8 5 19 12 8 19"/></svg>
                    </span>
                </button>
                <div class="music-track-meta">
                    <button type="button" class="music-track-title-btn js-play-music-track"
                        data-track-key="${tkeyAttr}" data-yt-id="${ytAttr}" data-preview-url="${previewAttr}"
                        data-label="${escapeHtml(playLabel)}">${headlineHtml}</button>
                    <div class="music-track-subline">
                        ${albumHtml ? `<button type="button" class="music-track-title-btn js-play-music-track" style="font-size:0.79rem;font-weight:500;color:var(--text-secondary);" data-track-key="${tkeyAttr}" data-yt-id="${ytAttr}" data-preview-url="${previewAttr}" data-label="${escapeHtml(playLabel)}" title="앨범 전체 수록곡 보기">앨범: ${albumHtml}</button>` : ''}
                        ${yearHtml}
                        ${genreHtml}
                        ${movieBtnHtml}
                    </div>
                </div>
                <div class="music-platform-icons" role="group" aria-label="음원 스트리밍 서비스 바로가기">
                    ${buildMusicPlatformIconsHtml(item.platform_links)}
                </div>
            </article>
        `;
    }

    function renderMusicChartTabs() {
        if (!els.musicChartTabs) return;
        els.musicChartTabs.innerHTML = state.musicChartsMeta.map((ch) => {
            const isActive = ch.code === state.activeMusicChart;
            return `<button type="button" class="ott-pill ${isActive ? 'active' : ''}" role="tab" aria-selected="${isActive ? 'true' : 'false'}" data-music-chart="${escapeHtml(ch.code)}">${escapeHtml(ch.label)}</button>`;
        }).join('');
    }

    function updateMusicCatalogStatsUI(stats) {
        if (!stats) return;
        state.musicCatalogStats = stats;
        if (els.musicCatalogStatsBadge) {
            els.musicCatalogStatsBadge.textContent = `누적 음원 ${stats.total_tracks || 0}곡 · 가수 ${stats.total_artists || 0}팀 · 앨범 ${stats.total_albums || 0}장`;
        }
        if (els.musicCatalogYearSelect && Array.isArray(stats.years)) {
            const prevVal = els.musicCatalogYearSelect.value;
            const opts = ['<option value="">전체 발매 연도</option>'].concat(
                stats.years.map((yr) => `<option value="${yr}">${yr}년</option>`)
            );
            els.musicCatalogYearSelect.innerHTML = opts.join('');
            if (prevVal) els.musicCatalogYearSelect.value = prevVal;
        }
    }

    function renderMusicChartGrid(items) {
        if (!els.musicChartGrid) return;
        if (!items || items.length === 0) {
            els.musicChartGrid.innerHTML = '<div class="slider-empty-state">표시할 음악 순위 데이터가 없습니다.</div>';
            return;
        }
        els.musicChartGrid.innerHTML = items
            .map((it) => buildMusicTrackRowHtml(it, true))
            .join('');
    }

    async function loadMusicChart(chartCode = null) {
        if (!els.musicChartGrid) return;
        if (chartCode) state.activeMusicChart = chartCode;
        renderMusicChartTabs();
        if (els.musicChartSummaryText) {
            els.musicChartSummaryText.textContent = '공식 음악 순위 및 곡·앨범·가수·연도 정보를 불러오는 중...';
        }

        try {
            const data = await apiFetch(`/api/music/charts?chart=${encodeURIComponent(state.activeMusicChart)}`);
            if (Array.isArray(data.available_charts) && data.available_charts.length > 0) {
                state.musicChartsMeta = data.available_charts;
                if (data.chart && data.chart.code) {
                    state.activeMusicChart = data.chart.code;
                }
                renderMusicChartTabs();
            }
            state.musicChartItems = data.items || [];
            updateMusicCatalogStatsUI(data.catalog_stats);
            renderMusicChartGrid(state.musicChartItems);

            if (els.musicChartSummaryText) {
                const desc = (data.chart && data.chart.description) || 'YouTube Music 공식 음악 순위';
                const cacheTag = data.cached ? 'DB 캐시 응답' : '실시간 갱신 · DB 저장 완료';
                els.musicChartSummaryText.textContent = `${desc} (전체 ${state.musicChartItems.length}곡 유동 노출 · ${cacheTag})`;
            }
        } catch (err) {
            els.musicChartGrid.innerHTML = `<div class="slider-empty-state">${escapeHtml(err.message || '음악 순위를 불러오지 못했습니다.')}</div>`;
        }
    }

    let albumYtPlayer = null;
    let albumYtPlayerReady = false;
    let currentAlbumYtId = '';
    let lastAlbumAutoEndTs = 0;

    function disableYouTubePlayerCaptions(player) {
        if (!player) return;
        try {
            if (typeof player.setOption === 'function') {
                player.setOption('captions', 'track', {});
                player.setOption('cc', 'track', {});
            }
            if (typeof player.unloadModule === 'function') {
                player.unloadModule('captions');
                player.unloadModule('cc');
            }
        } catch (e) {}
    }

    function ensureYouTubeIframeApi(timeoutMs = 4000) {
        if (window.YT && window.YT.Player) return Promise.resolve(true);
        if (!document.querySelector('script[data-yt-iframe-api="1"]')) {
            const tag = document.createElement('script');
            tag.src = 'https://www.youtube.com/iframe_api';
            tag.async = true;
            tag.dataset.ytIframeApi = '1';
            document.head.appendChild(tag);
        }
        return new Promise((resolve) => {
            const start = Date.now();
            const timer = setInterval(() => {
                if (window.YT && window.YT.Player) {
                    clearInterval(timer);
                    resolve(true);
                } else if (Date.now() - start >= timeoutMs) {
                    clearInterval(timer);
                    resolve(false);
                }
            }, 80);
        });
    }

    function destroyAlbumYtPlayer() {
        albumYtPlayerReady = false;
        currentAlbumYtId = '';
        if (albumYtPlayer) {
            try { albumYtPlayer.stopVideo(); } catch (e) {}
            try { albumYtPlayer.destroy(); } catch (e) {}
            albumYtPlayer = null;
        }
    }

    function handleAlbumTrackEnded() {
        const now = Date.now();
        if (now - lastAlbumAutoEndTs < 450) return;
        lastAlbumAutoEndTs = now;

        const tracks = state.activeAlbumTracks || [];
        if (tracks.length === 0) return;
        const curIdx = tracks.findIndex((t) => t.track_key === state.activeAlbumTrackKey);
        const isLastTrack = curIdx >= tracks.length - 1;
        if (isLastTrack && !state.albumLoopEnabled) {
            return;
        }
        const nextIdx = curIdx < 0 ? 0 : (curIdx + 1) % tracks.length;
        activateAlbumTrackPlayback(tracks[nextIdx].track_key, null, true);
    }

    function handleAlbumVideoError() {
        const tracks = state.activeAlbumTracks || [];
        const curTrack = tracks.find((t) => t.track_key === state.activeAlbumTrackKey);
        const audioEl = document.getElementById('albumAudioPlayer');
        const videoPane = document.getElementById('albumVideoPane');
        const audioPane = document.getElementById('albumAudioPane');
        if (curTrack && curTrack.preview_url && audioEl) {
            destroyAlbumYtPlayer();
            if (videoPane) videoPane.style.display = 'none';
            if (audioPane) audioPane.style.display = 'flex';
            audioEl.src = curTrack.preview_url;
            audioEl.play().catch(() => {});
            return;
        }
        if (tracks.length > 1) {
            handleAlbumTrackEnded();
        }
    }

    window.addEventListener('message', (ev) => {
        if (albumYtPlayerReady) return;
        if (!els.musicAlbumModal || !els.musicAlbumModal.classList.contains('open')) return;
        if (typeof ev.data !== 'string' || ev.data.indexOf('playerState') === -1) return;
        try {
            const msg = JSON.parse(ev.data);
            if (msg && msg.event === 'infoDelivery' && msg.info && msg.info.playerState === 0) {
                handleAlbumTrackEnded();
            }
        } catch (err) {}
    });

    function stopAlbumModalMedia() {
        state.albumPlaySeq += 1;
        destroyAlbumYtPlayer();
        const iframeEl = document.getElementById('albumVideoIframe');
        if (iframeEl) iframeEl.src = '';
        const audioEl = document.getElementById('albumAudioPlayer');
        if (audioEl) {
            try { audioEl.pause(); } catch (e) {}
            audioEl.removeAttribute('src');
        }
    }

    function closeMusicAlbumModal() {
        stopAlbumModalMedia();
        if (els.musicAlbumModal) {
            els.musicAlbumModal.classList.remove('open');
        }
    }

    function resolveAlbumReleaseTypeBadge(alb, tracks) {
        const validCodes = {
            single: '싱글',
            ep: 'EP · 미니앨범',
            studio: '정규앨범',
            ost: 'OST',
            live: '라이브 앨범',
            compilation: '컴필레이션',
        };
        const code = String((alb && alb.album_type) || '').trim().toLowerCase();
        if (code && validCodes[code]) {
            return { code, label: (alb.album_type_label || validCodes[code]).trim() };
        }
        const name = String((alb && alb.album_name) || '').trim();
        const genre = String((alb && alb.genre) || '').trim().toLowerCase();
        const akey = String((alb && alb.album_key) || '').trim().toLowerCase();
        const tc = Number((tracks && tracks.length) || (alb && alb.track_count) || 0);
        if (akey.startsWith('ost_alb_') || genre === 'soundtrack' || /\bost\b|soundtrack|사운드트랙/i.test(name)) {
            return { code: 'ost', label: 'OST' };
        }
        if (akey.startsWith('single_') || /-\s*single\s*$|\(\s*single|\bsingle\s+album\b/i.test(name)) {
            return { code: 'single', label: '싱글' };
        }
        if (/-\s*ep\s*$|\(\s*ep\s*\)|\bmini\s+album\b|미니\s*앨범/i.test(name)) {
            return { code: 'ep', label: 'EP · 미니앨범' };
        }
        if (tc >= 1 && tc <= 3) return { code: 'single', label: '싱글' };
        if (tc >= 4 && tc <= 6) return { code: 'ep', label: 'EP · 미니앨범' };
        return { code: 'studio', label: '정규앨범' };
    }

    function formatMusicCopyrightText(alb) {
        if (!alb) return '';
        const prebuilt = String(alb.copyright_display || '').trim();
        if (prebuilt) return prebuilt;
        const raw = String(alb.copyright || '').replace(/\s+/g, ' ').trim();
        if (!raw) return '';
        let cleaned = raw.replace(/\b((?:19|20)\d{2})(?:[\s,/]+\1)+\b/g, '$1').replace(/\s*,\s*/g, ', ');
        let body = cleaned.replace(/^(?:[℗©]|\(p\)|\(c\))\s*/i, '').trim();
        let year = '';
        const yrMatch = body.match(/^((?:19|20)\d{2})[\s,.\-·]*(.*)$/);
        if (yrMatch) {
            year = yrMatch[1];
            body = yrMatch[2].trim();
            while (body.startsWith(year)) {
                body = body.slice(year.length).replace(/^[\s,.\-·]+/, '');
            }
        }
        const parts = body.split(/(?:,\s*|\s+)(?:exclusively\s+)?(?:under\s+licen[cs]e\s+to|licensed\s+to|distributed\s+by)\s+/i);
        const holder = (parts[0] || '').replace(/^[\s,.\-·]+|[\s,.\-·]+$/g, '');
        const distributor = (parts[1] || '').replace(/^[\s,.\-·]+|[\s,.\-·]+$/g, '');
        const holderPart = [year, holder].filter(Boolean).join(' ').trim();
        if (holderPart && distributor) return `음원 권리(℗) ${holderPart} · 유통: ${distributor}`;
        if (holderPart) return `음원 권리(℗) ${holderPart}`;
        if (distributor) return `음원 유통: ${distributor}`;
        return cleaned;
    }

    function renderMusicAlbumModalContent() {
        if (!els.musicAlbumModalBody || !state.activeMusicAlbum) return;
        destroyAlbumYtPlayer();

        const alb = state.activeMusicAlbum;
        const tracks = state.activeAlbumTracks || [];
        if (els.musicAlbumModalTitle) {
            els.musicAlbumModalTitle.innerHTML = formatKoreanBilingualHeadlineHtml(alb);
        }

        const hasCover = Boolean(alb.artwork_cache_url || alb.artwork_remote_url);
        const coverHtml = hasCover
            ? `<img class="album-hero-cover-img" ${mediaImgAttrs(alb.artwork_cache_url, alb.artwork_remote_url)} alt="${escapeHtml(alb.album_name)} 앨범 커버">`
            : `<span style="display:flex;width:100%;height:100%;align-items:center;justify-content:center;font-size:2rem;color:var(--text-muted);" aria-hidden="true">♪</span>`;

        const albGenreText = (alb.genre_display || alb.genre || 'Music').trim();
        const relType = resolveAlbumReleaseTypeBadge(alb, tracks);
        const dateChips = [];
        if (alb.release_year) dateChips.push(`${escapeHtml(String(alb.release_year))}년`);
        if (alb.release_date) dateChips.push(`발매 ${escapeHtml(alb.release_date)}`);

        const heroBadgesHtml = [
            albGenreText ? `<span class="album-genre-badge">${escapeHtml(albGenreText)}</span>` : '',
            `<span class="album-release-type-badge type-${escapeHtml(relType.code)}" title="음반 유형: ${escapeHtml(relType.label)}">${escapeHtml(relType.label)}</span>`,
            dateChips.length > 0 ? `<span class="album-hero-date-meta">${dateChips.join(' · ')}</span>` : '',
        ].filter(Boolean).join('');

        const statsLine = [
            `총 ${tracks.length}곡`,
            alb.total_duration_label ? alb.total_duration_label : '',
        ].filter(Boolean).join(' · ');

        const hasAnyPreview = tracks.some((t) => Boolean(t.preview_url));

        const tracksHtml = tracks.map((t, idx) => {
            const trkNum = t.track_number || (idx + 1);
            const isPlaying = t.track_key === state.activeAlbumTrackKey;
            const durText = t.duration_label || '';
            const trkGenre = (t.genre_display || '').trim();
            const subGenreInfo = (trkGenre && trkGenre !== albGenreText) ? trkGenre : '';
            const trkHeadlineHtml = formatKoreanBilingualHeadlineHtml(t);
            return `
                <div class="album-track-item ${isPlaying ? 'playing' : ''}" data-album-track-key="${escapeHtml(t.track_key)}">
                    <span class="album-trk-num">${isPlaying ? '▶' : escapeHtml(String(trkNum))}</span>
                    <button type="button" class="album-trk-select-btn js-select-album-track" data-track-key="${escapeHtml(t.track_key)}">
                        <span class="album-trk-title">${trkHeadlineHtml}</span>
                        ${subGenreInfo ? `<span class="album-trk-artist">${escapeHtml(subGenreInfo)}</span>` : ''}
                    </button>
                    <span class="album-trk-duration">${escapeHtml(durText)}</span>
                    <div class="music-platform-icons" role="group" aria-label="${escapeHtml(t.title)} 스트리밍 바로가기">
                        ${buildMusicPlatformIconsHtml(t.platform_links)}
                    </div>
                </div>
            `;
        }).join('');

        const albTitleHtml = formatKoreanBilingualSingleFieldHtml(stripAlbumFormatSuffix(alb.album_name), stripAlbumFormatSuffix(alb.album_name_en), Boolean(alb.is_korean));
        const albArtistHtml = formatKoreanBilingualSingleFieldHtml(alb.artist_name, alb.artist_name_en, Boolean(alb.is_korean));

        const copyrightText = formatMusicCopyrightText(alb);
        els.musicAlbumModalBody.innerHTML = `
            <div class="album-detail-hero">
                <div class="album-hero-cover-wrap">${coverHtml}</div>
                <div class="album-hero-info">
                    <div class="album-hero-badges">${heroBadgesHtml}</div>
                    <h3 class="album-hero-title">${albTitleHtml}</h3>
                    <div class="album-hero-artist">${albArtistHtml}</div>
                    <div class="album-hero-stats">${escapeHtml(statsLine)}</div>
                </div>
            </div>

            <div class="album-player-box">
                <div class="album-player-topbar">
                    <div class="album-now-playing">
                        <span class="album-now-badge">재생 중</span>
                        <span id="albumNowPlayingLabel">곡을 준비하는 중...</span>
                    </div>
                    <div class="album-player-controls">
                        <button type="button" id="albumPrevTrackBtn" class="btn-mini" title="이전 트랙">⏮ 이전</button>
                        <button type="button" id="albumNextTrackBtn" class="btn-mini" title="다음 트랙">다음 ⏭</button>
                        <button type="button" id="albumLoopToggleBtn" class="chip ${state.albumLoopEnabled ? 'active' : ''}" aria-pressed="${state.albumLoopEnabled ? 'true' : 'false'}" title="앨범 전체 수록곡 순환 재생">🔁 앨범 순환</button>
                        <div class="album-mode-switch" role="group" aria-label="재생 방식 전환">
                            <button type="button" class="chip js-album-play-mode ${state.albumPlayMode === 'video' ? 'active' : ''}" data-mode="video">전곡 영상·음원</button>
                            ${hasAnyPreview ? `<button type="button" class="chip js-album-play-mode ${state.albumPlayMode === 'audio' ? 'active' : ''}" data-mode="audio">연속 미리듣기</button>` : ''}
                        </div>
                    </div>
                </div>

                <div id="albumVideoPane" class="album-video-wrap" style="display:${state.albumPlayMode === 'video' ? 'block' : 'none'};">
                    <iframe id="albumVideoIframe" src="" title="앨범 수록곡 플레이어"
                        allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                        allowfullscreen></iframe>
                </div>

                <div id="albumAudioPane" class="album-audio-wrap" style="display:${state.albumPlayMode === 'audio' ? 'flex' : 'none'};">
                    <audio id="albumAudioPlayer" controls preload="auto"></audio>
                    <span id="albumAudioHint" class="album-audio-hint">앨범 전체 수록곡을 순서대로 자동 순환하며 연속 재생합니다.</span>
                </div>
            </div>

            <div class="album-tracklist-header">
                <span>수록곡 목록 (${tracks.length}곡 · 앨범 목록 자동 순환 재생)</span>
                <span>시간 · 바로가기</span>
            </div>

            <div id="albumTracklistWrap" class="album-tracklist">
                ${tracksHtml}
            </div>

            ${copyrightText ? `<div class="album-copyright-foot">${escapeHtml(copyrightText)}</div>` : ''}
        `;

        const audioEl = document.getElementById('albumAudioPlayer');
        if (audioEl) {
            audioEl.addEventListener('ended', () => {
                handleAlbumTrackEnded();
            });
        }
    }

    async function activateAlbumTrackPlayback(trackKey, modeOverride = null, autoScrollTrack = false) {
        const tracks = state.activeAlbumTracks || [];
        if (tracks.length === 0) return;

        const target = tracks.find((t) => t.track_key === trackKey) || tracks[0];
        state.activeAlbumTrackKey = target.track_key;
        if (modeOverride) {
            state.albumPlayMode = modeOverride;
        }

        const seq = ++state.albumPlaySeq;
        const trkIdx = tracks.findIndex((t) => t.track_key === target.track_key);
        const trkNum = target.track_number || (trkIdx + 1);

        // 트랙 하이라이트 및 번호/재생 기호 업데이트
        if (els.musicAlbumModalBody) {
            els.musicAlbumModalBody.querySelectorAll('.album-track-item').forEach((row, i) => {
                const key = row.dataset.albumTrackKey;
                const isCur = key === target.track_key;
                row.classList.toggle('playing', isCur);
                const numEl = row.querySelector('.album-trk-num');
                if (numEl) {
                    const rowTrack = tracks[i];
                    const n = (rowTrack && rowTrack.track_number) || (i + 1);
                    numEl.textContent = isCur ? '▶' : String(n);
                }
                if (isCur && autoScrollTrack && row.scrollIntoView) {
                    row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
                }
            });

            els.musicAlbumModalBody.querySelectorAll('.js-album-play-mode').forEach((b) => {
                b.classList.toggle('active', b.dataset.mode === state.albumPlayMode);
            });
        }

        const nowLabel = document.getElementById('albumNowPlayingLabel');
        const trkHeadlineText = (target.display_headline || `${target.artist_name} - ${target.title}`).trim();
        if (nowLabel) {
            nowLabel.textContent = `${trkNum}. ${trkHeadlineText}`;
        }

        const videoPane = document.getElementById('albumVideoPane');
        const audioPane = document.getElementById('albumAudioPane');
        const iframeEl = document.getElementById('albumVideoIframe');
        const audioEl = document.getElementById('albumAudioPlayer');

        let effectiveMode = state.albumPlayMode;
        if (effectiveMode === 'audio' && !target.preview_url) {
            effectiveMode = 'video';
        }

        if (effectiveMode === 'audio' && target.preview_url) {
            destroyAlbumYtPlayer();
            if (iframeEl) iframeEl.src = '';
            if (videoPane) videoPane.style.display = 'none';
            if (audioPane) audioPane.style.display = 'flex';
            if (audioEl) {
                if (audioEl.src === target.preview_url) {
                    audioEl.currentTime = 0;
                } else {
                    audioEl.src = target.preview_url;
                }
                audioEl.play().catch(() => {});
            }
            return;
        }

        // 기본 'video' 모드: 공식 YouTube 동영상 플레이어를 기본으로 내장 재생
        if (audioEl) {
            try { audioEl.pause(); } catch (e) {}
            audioEl.removeAttribute('src');
        }
        if (audioPane) audioPane.style.display = 'none';
        if (videoPane) videoPane.style.display = 'block';

        let ytId = (target.youtube_video_id || target.play_youtube_id || target.audio_youtube_id || '').trim();
        if (!ytId) {
            if (nowLabel) {
                nowLabel.textContent = `${trkNum}. ${target.title} — 공식 영상·음원 연결 중...`;
            }
            try {
                const resolved = await apiFetch(`/api/music/tracks/${encodeURIComponent(target.track_key)}/video?prefer_audio=false`);
                if (seq !== state.albumPlaySeq) return;
                if (resolved && resolved.youtube_video_id) {
                    ytId = resolved.youtube_video_id;
                    target.youtube_video_id = ytId;
                    target.play_youtube_id = target.play_youtube_id || ytId;
                    if (resolved.audio_youtube_id) {
                        target.audio_youtube_id = resolved.audio_youtube_id;
                    }
                    if (resolved.youtube_music_url) {
                        target.youtube_music_url = resolved.youtube_music_url;
                    }
                }
            } catch (err) {
                if (seq !== state.albumPlaySeq) return;
            }
            if (nowLabel) {
                nowLabel.textContent = `${trkNum}. ${trkHeadlineText}`;
            }
        }

        if (ytId) {
            if (albumYtPlayer && albumYtPlayerReady && typeof albumYtPlayer.loadVideoById === 'function') {
                if (currentAlbumYtId === ytId) {
                    try {
                        albumYtPlayer.seekTo(0, true);
                        albumYtPlayer.playVideo();
                    } catch (e) {
                        albumYtPlayer.loadVideoById(ytId);
                    }
                } else {
                    currentAlbumYtId = ytId;
                    albumYtPlayer.loadVideoById(ytId);
                }
                disableYouTubePlayerCaptions(albumYtPlayer);
                return;
            }

            if (albumYtPlayer && !albumYtPlayerReady) {
                destroyAlbumYtPlayer();
            }

            if (iframeEl) {
                const originParam = (window.location && window.location.origin && window.location.origin !== 'null')
                    ? `&origin=${encodeURIComponent(window.location.origin)}`
                    : '';
                iframeEl.src = `https://www.youtube.com/embed/${encodeURIComponent(ytId)}?autoplay=1&rel=0&playsinline=1&cc_load_policy=0&iv_load_policy=3&enablejsapi=1${originParam}`;
                currentAlbumYtId = ytId;

                const apiReady = await ensureYouTubeIframeApi(4000);
                if (seq !== state.albumPlaySeq) return;
                if (!els.musicAlbumModal || !els.musicAlbumModal.classList.contains('open')) return;

                const liveIframe = document.getElementById('albumVideoIframe');
                if (apiReady && liveIframe && !albumYtPlayer) {
                    albumYtPlayerReady = false;
                    albumYtPlayer = new window.YT.Player('albumVideoIframe', {
                        events: {
                            onReady: (ev) => {
                                albumYtPlayerReady = true;
                                disableYouTubePlayerCaptions(ev.target);
                            },
                            onApiChange: (ev) => {
                                disableYouTubePlayerCaptions(ev.target);
                            },
                            onStateChange: (ev) => {
                                if (ev.data === 1) {
                                    disableYouTubePlayerCaptions(ev.target);
                                } else if (ev.data === 0) {
                                    handleAlbumTrackEnded();
                                }
                            },
                            onError: () => {
                                handleAlbumVideoError();
                            },
                        },
                    });
                }
                return;
            }
        }

        // YouTube 쿼터 유예 등으로 영상 ID가 없을 때는 공식 오디오 미리듣기로 자동 무중단 전환
        if (target.preview_url && audioEl) {
            destroyAlbumYtPlayer();
            if (iframeEl) iframeEl.src = '';
            if (videoPane) videoPane.style.display = 'none';
            if (audioPane) audioPane.style.display = 'flex';
            audioEl.src = target.preview_url;
            audioEl.play().catch(() => {});
        }
    }

    function stepAlbumTrack(delta) {
        const tracks = state.activeAlbumTracks || [];
        if (tracks.length === 0) return;
        const curIdx = tracks.findIndex((t) => t.track_key === state.activeAlbumTrackKey);
        const nextIdx = curIdx < 0 ? 0 : (curIdx + delta + tracks.length) % tracks.length;
        activateAlbumTrackPlayback(tracks[nextIdx].track_key, null, true);
    }

    async function openMusicAlbumModal(trackKey, fallbackYtId = '', fallbackLabel = '') {
        if (!trackKey) return;
        if (!els.musicAlbumModal || !els.musicAlbumModalBody) {
            if (fallbackYtId) openVideoModal(fallbackYtId, fallbackLabel);
            return;
        }

        closeVideoModal();
        stopAlbumModalMedia();
        state.albumPlayMode = 'video';
        state.albumLoopEnabled = true;
        if (els.musicAlbumModalTitle) {
            els.musicAlbumModalTitle.textContent = '앨범 전체 수록곡 불러오는 중...';
        }
        els.musicAlbumModalBody.innerHTML = '<p style="color:var(--text-secondary);text-align:center;padding:32px 0;">앨범의 전체 수록곡 목록과 플레이어를 준비하는 중...</p>';
        els.musicAlbumModal.classList.add('open');

        try {
            const data = await apiFetch(`/api/music/tracks/${encodeURIComponent(trackKey)}/album`);
            state.activeMusicAlbum = data.album;
            state.activeAlbumTracks = data.tracks || [];
            state.activeAlbumTrackKey = data.selected_track_key || trackKey;
            if (data.catalog_stats) {
                updateMusicCatalogStatsUI(data.catalog_stats);
            }
            renderMusicAlbumModalContent();
            els.musicAlbumModal.scrollTop = 0;
            await activateAlbumTrackPlayback(state.activeAlbumTrackKey, null, false);
            checkHealth();
        } catch (err) {
            if (fallbackYtId) {
                closeMusicAlbumModal();
                openVideoModal(fallbackYtId, fallbackLabel);
                return;
            }
            const copyrightText = formatMusicCopyrightText(alb);
        els.musicAlbumModalBody.innerHTML = `<p style="color:#be123c;text-align:center;padding:24px 0;">${escapeHtml(err.message || '앨범 수록곡 정보를 불러오지 못했습니다.')}</p>`;
        }
    }

    async function handleMusicTrackAction(e) {
        const movieBtn = e.target.closest('.js-music-open-movie');
        if (movieBtn) {
            const mid = Number(movieBtn.dataset.movieId);
            if (mid) {
                if (els.musicCatalogModal) els.musicCatalogModal.classList.remove('open');
                closeMusicAlbumModal();
                openMovieDetailModal(mid);
            }
            return;
        }

        const playBtn = e.target.closest('.js-play-music-track');
        if (!playBtn) return;

        const existingYtId = (playBtn.dataset.ytId || '').trim();
        const label = playBtn.dataset.label || '음악 재생';
        const trackKey = (playBtn.dataset.trackKey || '').trim();

        await openMusicAlbumModal(trackKey, existingYtId, label);
    }

    async function loadMusicCatalogModalList() {
        if (!els.musicCatalogListBody) return;
        const q = (els.musicCatalogSearchInput ? els.musicCatalogSearchInput.value : '').trim();
        const yr = els.musicCatalogYearSelect ? els.musicCatalogYearSelect.value : '';
        els.musicCatalogListBody.innerHTML = '<p style="color:var(--text-secondary);text-align:center;padding:20px 0;">누적 음원 데이터셋을 조회하는 중...</p>';

        try {
            const params = new URLSearchParams({ limit: '200' });
            if (q) params.set('q', q);
            if (yr) params.set('year', yr);
            const data = await apiFetch(`/api/music/tracks?${params.toString()}`);
            state.musicCatalogItems = data.items || [];
            updateMusicCatalogStatsUI(data.stats);

            if (els.musicCatalogSummaryBar) {
                els.musicCatalogSummaryBar.textContent = `조회 결과 ${data.total || 0}곡 (표시 ${state.musicCatalogItems.length}곡 · 곡명 / 가수 / 수록 앨범 / 발매 연도 / 장르 정규화 저장)`;
            }

            if (state.musicCatalogItems.length === 0) {
                els.musicCatalogListBody.innerHTML = '<p style="color:var(--text-muted);text-align:center;padding:24px 0;">조건에 일치하는 저장 음원이 없습니다.</p>';
                return;
            }
            els.musicCatalogListBody.innerHTML = state.musicCatalogItems
                .map((it) => buildMusicTrackRowHtml(it, true))
                .join('');
        } catch (err) {
            els.musicCatalogListBody.innerHTML = `<p style="color:#be123c;text-align:center;padding:24px 0;">${escapeHtml(err.message || '음원 데이터셋 조회 실패')}</p>`;
        }
    }

    function openMusicCatalogModal() {
        if (!els.musicCatalogModal) return;
        els.musicCatalogModal.classList.add('open');
        loadMusicCatalogModalList();
    }

    function triggerDownloadBlob(filename, mimeType, content) {
        const blob = new Blob([content], { type: mimeType });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    function exportMusicCatalogCsv() {
        const rows = state.musicCatalogItems || [];
        const headers = ['title', 'title_en', 'artist_name', 'artist_name_en', 'album_name', 'album_name_en', 'is_korean', 'display_headline', 'album_type_label', 'track_number', 'disc_number', 'release_year', 'release_date', 'genre', 'subgenres_text', 'genre_display', 'source_provider', 'youtube_video_id', 'audio_youtube_id', 'itunes_track_id', 'itunes_collection_id'];
        const escapeCsv = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
        const lines = [headers.join(',')].concat(
            rows.map((r) => {
                const enrichedRow = Object.assign({}, r, {
                    subgenres_text: Array.isArray(r.subgenres) ? r.subgenres.join(' / ') : '',
                });
                return headers.map((h) => escapeCsv(enrichedRow[h])).join(',');
            })
        );
        triggerDownloadBlob('music_tracks_dataset.csv', 'text/csv;charset=utf-8;', '\uFEFF' + lines.join('\r\n'));
    }

    function exportMusicCatalogJson() {
        const rows = (state.musicCatalogItems || []).map((r) => ({
            track_key: r.track_key,
            title: r.title,
            artist_name: r.artist_name,
            album_name: r.album_name,
            track_number: r.track_number,
            disc_number: r.disc_number,
            release_year: r.release_year,
            release_date: r.release_date,
            genre: r.genre,
            subgenres: r.subgenres || [],
            genre_display: r.genre_display || r.genre,
            source_provider: r.source_provider,
            youtube_video_id: r.youtube_video_id,
            audio_youtube_id: r.audio_youtube_id,
            itunes_track_id: r.itunes_track_id,
            itunes_collection_id: r.itunes_collection_id,
        }));
        triggerDownloadBlob('music_tracks_dataset.json', 'application/json;charset=utf-8;', JSON.stringify(rows, null, 2));
    }

    // -------------------------
    // 이벤트 바인딩
    // -------------------------

    if (els.serverToggleBtn) {
        els.serverToggleBtn.addEventListener('click', () => {
            const isOpen = els.serverPanel.classList.toggle('open');
            els.serverToggleBtn.setAttribute('aria-expanded', String(isOpen));
        });
    }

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

    // [슬라이드 1] 상영관 개봉예정작 1장 롤링 슬라이드 이벤트
    if (els.upcomingPrevBtn) {
        els.upcomingPrevBtn.addEventListener('click', () => {
            stepUpcomingSlide(-1);
            restartUpcomingAutoplayTimer();
        });
    }

    if (els.upcomingNextBtn) {
        els.upcomingNextBtn.addEventListener('click', () => {
            stepUpcomingSlide(1);
            restartUpcomingAutoplayTimer();
        });
    }

    if (els.upcomingAutoplayBtn) {
        els.upcomingAutoplayBtn.addEventListener('click', () => {
            state.upcomingAutoplayEnabled = !state.upcomingAutoplayEnabled;
            restartUpcomingAutoplayTimer();
        });
    }

    if (els.upcomingDotsWrap) {
        els.upcomingDotsWrap.addEventListener('click', (e) => {
            const dot = e.target.closest('[data-up-idx]');
            if (!dot) return;
            goToUpcomingSlide(Number(dot.dataset.upIdx));
            restartUpcomingAutoplayTimer();
        });
    }

    if (els.upcomingSingleSliderSection) {
        els.upcomingSingleSliderSection.addEventListener('mouseenter', () => { state.upcomingHoverPaused = true; });
        els.upcomingSingleSliderSection.addEventListener('mouseleave', () => { state.upcomingHoverPaused = false; });
        els.upcomingSingleSliderSection.addEventListener('touchstart', () => { state.upcomingHoverPaused = true; }, { passive: true });
        els.upcomingSingleSliderSection.addEventListener('touchend', () => {
            setTimeout(() => { state.upcomingHoverPaused = false; }, SLIDER_AUTOPLAY_MS);
        }, { passive: true });
    }

    if (els.upcomingExcludeWatchedCheck) {
        els.upcomingExcludeWatchedCheck.addEventListener('change', () => loadUpcomingMovies());
    }

    // [슬라이드 2] 한국 7대 OTT 인기순위 가로 슬라이드 이벤트
    if (els.ottModeStrip) {
        els.ottModeStrip.addEventListener('click', (e) => {
            const tab = e.target.closest('.ott-tab');
            if (!tab) return;
            switchSliderTab(tab.dataset.provider);
        });
    }

    if (els.sliderPrevBtn) {
        els.sliderPrevBtn.addEventListener('click', () => {
            stepMainSlider(-1);
            restartSliderAutoplayTimer();
        });
    }

    if (els.sliderNextBtn) {
        els.sliderNextBtn.addEventListener('click', () => {
            stepMainSlider(1);
            restartSliderAutoplayTimer();
        });
    }

    if (els.sliderAutoplayBtn) {
        els.sliderAutoplayBtn.addEventListener('click', () => {
            state.sliderAutoplayEnabled = !state.sliderAutoplayEnabled;
            restartSliderAutoplayTimer();
        });
    }

    if (els.mainSliderSection) {
        els.mainSliderSection.addEventListener('mouseenter', () => { state.sliderHoverPaused = true; });
        els.mainSliderSection.addEventListener('mouseleave', () => { state.sliderHoverPaused = false; });
        els.mainSliderSection.addEventListener('touchstart', () => { state.sliderHoverPaused = true; }, { passive: true });
        els.mainSliderSection.addEventListener('touchend', () => {
            setTimeout(() => { state.sliderHoverPaused = false; }, SLIDER_AUTOPLAY_MS);
        }, { passive: true });
    }

    if (els.upSortDateBtn) {
        els.upSortDateBtn.addEventListener('click', () => {
            state.upcomingSort = 'date';
            els.upSortDateBtn.classList.add('active');
            if (els.upSortPopBtn) els.upSortPopBtn.classList.remove('active');
            loadUpcomingMovies();
        });
    }

    if (els.upSortPopBtn) {
        els.upSortPopBtn.addEventListener('click', () => {
            state.upcomingSort = 'popularity';
            els.upSortPopBtn.classList.add('active');
            if (els.upSortDateBtn) els.upSortDateBtn.classList.remove('active');
            loadUpcomingMovies();
        });
    }

    if (els.upcomingGenreSelect) {
        els.upcomingGenreSelect.addEventListener('change', () => loadUpcomingMovies());
    }

    if (els.ottExcludeWatchedCheck) {
        els.ottExcludeWatchedCheck.addEventListener('change', () => {
            refreshMainSlider();
        });
    }

    // 통합 계정·취향 설정 컨트롤 이벤트
    if (els.bannerOpenPrefBtn) {
        els.bannerOpenPrefBtn.addEventListener('click', () => openAccountModal({ scrollToPrefs: true }));
    }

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
    if (els.watchedModalBtn) {
        els.watchedModalBtn.addEventListener('click', () => openWatchedModal('search'));
    }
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
    if (els.openWishlistModalBtn) {
        els.openWishlistModalBtn.addEventListener('click', openWishlistModal);
    }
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

    // 계정 관리 모달 및 우측 상단 계정 요약 팝업 이벤트
    els.closeAccountModalBtn.addEventListener('click', () => els.accountModal.classList.remove('open'));
    if (els.accountLogoutBtn) {
        els.accountLogoutBtn.addEventListener('click', handleLogout);
    }

    if (els.accountSummaryPopover) {
        els.accountSummaryPopover.addEventListener('click', (e) => {
            const movieBtn = e.target.closest('[data-pop-movie-id]');
            if (movieBtn) {
                const mid = Number(movieBtn.dataset.popMovieId);
                closeAccountSummaryPopover();
                if (mid) openMovieDetailModal(mid);
                return;
            }
            const actionBtn = e.target.closest('[data-pop-action]');
            if (!actionBtn) return;
            const act = actionBtn.dataset.popAction;
            closeAccountSummaryPopover();
            if (act === 'open-account') {
                openAccountModal();
            } else if (act === 'open-prefs') {
                if (state.currentUser) {
                    openAccountModal({ scrollToPrefs: true });
                } else {
                    state.pendingOpenPrefAfterLogin = true;
                    openAuthModal();
                }
            } else if (act === 'open-wishlist') {
                openWishlistModal();
            } else if (act === 'open-watched') {
                openWatchedModal('list');
            } else if (act === 'open-watched-search') {
                openWatchedModal('search');
            } else if (act === 'open-auth') {
                openAuthModal();
            } else if (act === 'logout') {
                handleLogout();
            }
        });
    }

    document.addEventListener('click', (e) => {
        if (state.summaryPopoverOpen && els.authActionArea && !els.authActionArea.contains(e.target)) {
            closeAccountSummaryPopover();
        }
    });

    els.accountVisibilityChips.addEventListener('click', async (e) => {
        const chip = e.target.closest('.chip');
        if (!chip || !state.currentUser) return;
        const nextMode = chip.dataset.vis;
        if (!nextMode) return;

        renderVisibilityChipsInAccount(nextMode);
        try {
            const data = await apiFetch('/api/auth/review-visibility', {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ review_visibility_mode: nextMode }),
            });
            state.currentUser = data.user;
            populateAccountModal();
            setAccountAlert(data.message || '공개 범위 설정이 저장되었습니다.', 'success');
            if (els.watchedModal.classList.contains('open')) {
                loadWatchedListRows();
            }
        } catch (err) {
            setAccountAlert(err.message || '공개 범위 변경에 실패했습니다.');
        }
    });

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

    // 메인 필터 & 카드 클릭 이벤트 (영화 메인 페이지 전용 요소 안전 가드)
    if (els.genreSelect) {
        els.genreSelect.addEventListener('change', loadRecommendations);
    }
    if (els.applyFilterBtn) {
        els.applyFilterBtn.addEventListener('click', loadRecommendations);
    }

    if (els.includeOstToggle) {
        els.includeOstToggle.addEventListener('change', () => {
            localStorage.setItem(STORAGE_OST_PREF, String(els.includeOstToggle.checked));
            loadRecommendations();
        });
    }

    document.querySelectorAll('.preset-chips .chip').forEach((chip) => {
        chip.addEventListener('click', () => {
            document.querySelectorAll('.preset-chips .chip').forEach((c) => c.classList.remove('active'));
            chip.classList.add('active');
            if (els.yearFromInput) els.yearFromInput.value = chip.dataset.from || '';
            if (els.yearToInput) els.yearToInput.value = chip.dataset.to || '';
            loadRecommendations();
        });
    });

    function handleMovieCardInteraction(e) {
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
            return;
        }
        const detailTrigger = e.target.closest('.js-open-detail');
        if (detailTrigger) {
            openMovieDetailModal(Number(detailTrigger.dataset.id));
        }
    }

    if (els.movieContainer) {
        els.movieContainer.addEventListener('click', handleMovieCardInteraction);
    }
    if (els.upcomingSingleTrack) {
        els.upcomingSingleTrack.addEventListener('click', handleMovieCardInteraction);
    }
    if (els.mainSliderTrack) {
        els.mainSliderTrack.addEventListener('click', handleMovieCardInteraction);
    }

    els.watchedModalBody.addEventListener('click', (e) => {
        const detailTrigger = e.target.closest('.js-open-detail');
        if (detailTrigger) {
            openMovieDetailModal(Number(detailTrigger.dataset.id));
        }
    });

    els.detailModalBody.addEventListener('click', (e) => {
        const personTrigger = e.target.closest('.js-open-person');
        if (personTrigger) {
            const pid = Number(personTrigger.dataset.personId);
            const role = personTrigger.dataset.role || '';
            if (pid) openPersonFilmographyModal(pid, role);
        }
    });

    els.backToPersonBtn.addEventListener('click', () => {
        const prev = state.returnToPerson;
        if (prev && prev.personId) {
            openPersonFilmographyModal(prev.personId, prev.role || '', prev.sort || 'popularity', prev.tab || null);
        }
    });

    els.personModalBody.addEventListener('click', async (e) => {
        const tabBtn = e.target.closest('.js-person-tab');
        if (tabBtn) {
            state.personActiveTab = tabBtn.dataset.tab;
            renderPersonFilmographyContent();
            return;
        }
        const sortBtn = e.target.closest('.js-person-sort');
        if (sortBtn && state.activePersonData && state.activePersonData.person) {
            const nextSort = sortBtn.dataset.sort;
            if (nextSort && nextSort !== state.personSort) {
                await openPersonFilmographyModal(
                    state.activePersonData.person.id,
                    '',
                    nextSort,
                    state.personActiveTab
                );
            }
            return;
        }
        const wishBtn = e.target.closest('.js-person-toggle-wish');
        if (wishBtn && state.activePersonData) {
            const mid = Number(wishBtn.dataset.id);
            const saved = wishBtn.dataset.saved === '1';
            try {
                if (saved) {
                    await apiFetch(`/api/wishlist/${mid}`, { method: 'DELETE' });
                } else {
                    await apiFetch('/api/wishlist', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            movie_id: mid,
                            title: wishBtn.dataset.title,
                            poster_path: wishBtn.dataset.poster || null,
                            release_date: wishBtn.dataset.release || '',
                            vote_average: Number(wishBtn.dataset.rating || 0),
                        }),
                    });
                }
                const listA = state.activePersonData.directed || [];
                const listB = state.activePersonData.acted || [];
                [...listA, ...listB].forEach((x) => {
                    if (x.id === mid) x.is_wishlisted = !saved;
                });
                renderPersonFilmographyContent();
                await refreshCurrentMainView();
            } catch (err) {
                alert('보고 싶은 영화 처리에 실패했습니다.');
            }
            return;
        }
        const movieTrigger = e.target.closest('.js-person-open-movie');
        if (movieTrigger && state.activePersonData && state.activePersonData.person) {
            const mid = Number(movieTrigger.dataset.id);
            const fromPerson = {
                personId: state.activePersonData.person.id,
                tab: state.personActiveTab,
                sort: state.personSort,
            };
            els.personFilmographyModal.classList.remove('open');
            openMovieDetailModal(mid, fromPerson);
        }
    });

    els.closePersonModalBtn.addEventListener('click', () => els.personFilmographyModal.classList.remove('open'));
    els.closeDetailModalBtn.addEventListener('click', () => els.movieDetailModal.classList.remove('open'));
    els.closeVideoModalBtn.addEventListener('click', closeVideoModal);
    if (els.closeMusicCatalogModalBtn) {
        els.closeMusicCatalogModalBtn.addEventListener('click', () => els.musicCatalogModal.classList.remove('open'));
    }
    if (els.closeMusicAlbumModalBtn) {
        els.closeMusicAlbumModalBtn.addEventListener('click', closeMusicAlbumModal);
    }
    if (els.musicAlbumModalBody) {
        els.musicAlbumModalBody.addEventListener('click', (e) => {
            const trkBtn = e.target.closest('.js-select-album-track');
            if (trkBtn && trkBtn.dataset.trackKey) {
                activateAlbumTrackPlayback(trkBtn.dataset.trackKey);
                return;
            }
            const modeBtn = e.target.closest('.js-album-play-mode');
            if (modeBtn && modeBtn.dataset.mode) {
                activateAlbumTrackPlayback(state.activeAlbumTrackKey, modeBtn.dataset.mode);
                return;
            }
            const loopBtn = e.target.closest('#albumLoopToggleBtn');
            if (loopBtn) {
                state.albumLoopEnabled = !state.albumLoopEnabled;
                loopBtn.classList.toggle('active', state.albumLoopEnabled);
                loopBtn.setAttribute('aria-pressed', state.albumLoopEnabled ? 'true' : 'false');
                return;
            }
            if (e.target.closest('#albumPrevTrackBtn')) {
                stepAlbumTrack(-1);
                return;
            }
            if (e.target.closest('#albumNextTrackBtn')) {
                stepAlbumTrack(1);
            }
        });
    }
    if (els.openMusicCatalogBtn) {
        els.openMusicCatalogBtn.addEventListener('click', openMusicCatalogModal);
    }
    if (els.musicChartTabs) {
        els.musicChartTabs.addEventListener('click', (e) => {
            const tab = e.target.closest('[data-music-chart]');
            if (tab && tab.dataset.musicChart && tab.dataset.musicChart !== state.activeMusicChart) {
                loadMusicChart(tab.dataset.musicChart);
            }
        });
    }
    if (els.musicChartGrid) {
        els.musicChartGrid.addEventListener('click', handleMusicTrackAction);
    }
    if (els.musicCatalogListBody) {
        els.musicCatalogListBody.addEventListener('click', handleMusicTrackAction);
    }
    if (els.musicCatalogFilterForm) {
        els.musicCatalogFilterForm.addEventListener('submit', (e) => {
            e.preventDefault();
            loadMusicCatalogModalList();
        });
    }
    if (els.musicCatalogYearSelect) {
        els.musicCatalogYearSelect.addEventListener('change', () => loadMusicCatalogModalList());
    }
    if (els.exportMusicCsvBtn) {
        els.exportMusicCsvBtn.addEventListener('click', exportMusicCatalogCsv);
    }
    if (els.exportMusicJsonBtn) {
        els.exportMusicJsonBtn.addEventListener('click', exportMusicCatalogJson);
    }

    [els.videoModal, els.watchedModal, els.wishlistModal, els.authModal, els.accountModal, els.movieDetailModal, els.personFilmographyModal, els.musicCatalogModal, els.musicAlbumModal].filter(Boolean).forEach((m) => {
        m.addEventListener('click', (e) => {
            if (e.target === m) {
                if (m === els.videoModal) closeVideoModal();
                else if (m === els.musicAlbumModal) closeMusicAlbumModal();
                else m.classList.remove('open');
            }
        });
    });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape') {
            closeAccountSummaryPopover();
            closeVideoModal();
            closeMusicAlbumModal();
            [els.watchedModal, els.wishlistModal, els.authModal, els.accountModal, els.movieDetailModal, els.personFilmographyModal, els.musicCatalogModal].filter(Boolean).forEach((m) => m.classList.remove('open'));
        }
    });

    // 초기 실행: 영화 페이지(index.html)와 별도 음악 페이지(music.html) 각각 전용 뷰만 구동
    (async function init() {
        syncDomainNavLinks();
        await restoreSession();
        await checkHealth();
        await loadGenres();
        await loadOttProviders();
        await loadPreferences();
        await refreshCurrentMainView();
        if (els.upcomingSingleTrack) {
            restartUpcomingAutoplayTimer();
        }
        if (els.mainSliderTrack) {
            restartSliderAutoplayTimer();
        }
    })();
})();
