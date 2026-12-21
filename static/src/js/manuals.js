/** @odoo-module **/

/*
 * Visor de PDF para Copier Company
 * Compatible con Odoo 20.
 *
 * Implementación JavaScript nativa.
 * No requiere jQuery.
 */

(() => {
    "use strict";

    const PDFJS_VERSION = "3.11.174";

    const PDFJS_URL =
        `https://cdnjs.cloudflare.com/ajax/libs/pdf.js/${PDFJS_VERSION}/pdf.min.js`;

    const PDFJS_WORKER_URL =
        `https://cdnjs.cloudflare.com/ajax/libs/pdf.js/${PDFJS_VERSION}/pdf.worker.min.js`;

    const MIN_SCALE = 0.5;
    const MAX_SCALE = 3.0;
    const ZOOM_STEP = 0.25;
    const SEARCH_BATCH_SIZE = 5;

    let pdfLibraryPromise = null;

    // =========================================================
    // FUNCIONES AUXILIARES
    // =========================================================

    function createElement(tagName, className = "", styles = {}) {
        const element = document.createElement(tagName);

        if (className) {
            element.className = className;
        }

        Object.assign(element.style, styles);

        return element;
    }

    function createButton(className, icon, title, callback) {
        const button = document.createElement("button");

        button.type = "button";
        button.className = className;
        button.title = title;
        button.setAttribute("aria-label", title);

        if (icon) {
            const iconElement = document.createElement("i");

            iconElement.className = icon;
            iconElement.setAttribute("aria-hidden", "true");

            button.appendChild(iconElement);
        }

        if (callback) {
            button.addEventListener("click", callback);
        }

        return button;
    }

    function setText(element, text) {
        if (element) {
            element.textContent = String(text ?? "");
        }
    }

    function setDisabled(element, disabled) {
        if (element) {
            element.disabled = Boolean(disabled);
        }
    }

    function showElement(element) {
        if (element) {
            element.style.display = "";
        }
    }

    function hideElement(element) {
        if (element) {
            element.style.display = "none";
        }
    }

    function escapeRegExp(value) {
        return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }

    function waitForNextTask() {
        return new Promise((resolve) => {
            window.setTimeout(resolve, 0);
        });
    }

    // =========================================================
    // CARGAR LIBRERÍA PDF.JS
    // =========================================================

    function loadPdfLibrary() {
        if (
            window.pdfjsLib &&
            window.pdfjsLib.version === PDFJS_VERSION
        ) {
            window.pdfjsLib.GlobalWorkerOptions.workerSrc =
                PDFJS_WORKER_URL;

            return Promise.resolve(window.pdfjsLib);
        }

        if (pdfLibraryPromise) {
            return pdfLibraryPromise;
        }

        pdfLibraryPromise = new Promise((resolve, reject) => {
            const script = document.createElement("script");

            script.src = PDFJS_URL;
            script.async = true;

            script.addEventListener(
                "load",
                () => {
                    const library = window.pdfjsLib;

                    if (!library || typeof library.getDocument !== "function") {
                        reject(
                            new Error("La librería PDF.js no está disponible.")
                        );
                        return;
                    }

                    if (library.version !== PDFJS_VERSION) {
                        reject(
                            new Error("La versión de PDF.js no coincide.")
                        );
                        return;
                    }

                    library.GlobalWorkerOptions.workerSrc =
                        PDFJS_WORKER_URL;

                    resolve(library);
                },
                { once: true }
            );

            script.addEventListener(
                "error",
                () => {
                    reject(
                        new Error("No se pudo cargar la librería PDF.js.")
                    );
                },
                { once: true }
            );

            document.head.appendChild(script);
        }).catch((error) => {
            pdfLibraryPromise = null;

            throw error;
        });

        return pdfLibraryPromise;
    }

    // =========================================================
    // CLASE PRINCIPAL DEL VISOR
    // =========================================================

    class CopierPdfViewer {
        constructor(container) {
            this.container = container;

            this.pdfUrl = container.dataset.pdfUrl;

            this.pdfjsLib = null;
            this.pdfDoc = null;
            this.loadingTask = null;
            this.renderTask = null;

            this.currentPage = 1;
            this.totalPages = 0;
            this.currentScale = 1.0;

            this.canvas = null;
            this.canvasContainer = null;
            this.pageSurface = null;
            this.textLayer = null;
            this.viewer = null;

            this.pageInput = null;
            this.pageIndicator = null;
            this.loadingIndicator = null;
            this.errorIndicator = null;

            this.firstButton = null;
            this.prevButton = null;
            this.nextButton = null;
            this.lastButton = null;

            this.renderSequence = 0;
            this.renderedPage = null;
            this.renderedViewport = null;

            this.searchText = "";
            this.searchMatches = [];
            this.searchMatchIndex = -1;
            this.searchActive = false;
            this.searchInProgress = false;
            this.searchSequence = 0;

            this.searchInput = null;
            this.searchPrev = null;
            this.searchNext = null;
            this.searchResults = null;
            this.searchButton = null;
            this.cancelButton = null;

            this.zoomInButton = null;
            this.zoomOutButton = null;

            this.pointerInsideViewer = false;

            this.searchMessageTimer = null;

            this.abortController = new AbortController();

            this.textContentCache = new Map();
        }

        // =====================================================
        // INICIALIZAR
        // =====================================================

        async initialize() {
            if (!this.pdfUrl) {
                return;
            }

            try {
                this.pdfjsLib = await loadPdfLibrary();

                this.createViewer();
                this.setupSearch();
                this.setupZoom();
                this.preventUnwantedActions();

                await this.loadPdf();
            } catch (error) {
                console.error(
                    "Copier PDF Viewer: no se pudo inicializar el visor.",
                    error
                );

                this.container.replaceChildren();

                const alert = createElement(
                    "div",
                    "alert alert-danger"
                );

                alert.setAttribute("role", "alert");

                alert.textContent =
                    "No se pudo cargar el visor de PDF.";

                this.container.appendChild(alert);
            }
        }

        addListener(element, eventName, callback) {
            if (!element) {
                return;
            }

            element.addEventListener(
                eventName,
                callback,
                {
                    signal: this.abortController.signal,
                }
            );
        }

        // =====================================================
        // CREAR ESTRUCTURA DEL VISOR
        // =====================================================

        createViewer() {
            this.container.replaceChildren();

            this.viewer = createElement(
                "div",
                "w-100 h-100"
            );

            this.viewer.id = "pdfViewer";

            this.canvasContainer = createElement(
                "div",
                "canvas-container",
                {
                    width: "100%",
                    height: "90%",
                    overflow: "auto",
                    position: "relative",
                }
            );

            this.pageSurface = createElement(
                "div",
                "",
                {
                    position: "relative",
                    display: "inline-block",
                    verticalAlign: "top",
                }
            );

            this.canvas = createElement(
                "canvas",
                "",
                {
                    display: "block",
                    maxWidth: "none",
                    flexShrink: "0",
                }
            );

            this.canvas.id = "pdf-canvas";

            this.textLayer = createElement(
                "div",
                "",
                {
                    position: "absolute",
                    left: "0",
                    top: "0",
                    right: "0",
                    bottom: "0",
                    overflow: "hidden",
                    pointerEvents: "none",
                }
            );

            this.textLayer.id = "textLayer";

            this.pageSurface.append(
                this.canvas,
                this.textLayer
            );

            this.canvasContainer.appendChild(
                this.pageSurface
            );

            this.viewer.appendChild(
                this.canvasContainer
            );

            this.createNavigation();

            this.container.appendChild(this.viewer);

            this.updateNavigation();
        }

        // =====================================================
        // CREAR NAVEGACIÓN
        // =====================================================

        createNavigation() {
            const navbar = createElement(
                "div",
                "pdf-navbar d-flex justify-content-between align-items-center mt-2 flex-wrap gap-2"
            );

            const leftGroup = createElement(
                "div",
                "btn-group"
            );

            const rightGroup = createElement(
                "div",
                "btn-group"
            );

            this.firstButton = createButton(
                "btn btn-sm btn-secondary",
                "fa fa-step-backward",
                "Primera página",
                () => this.goToPage(1)
            );

            this.prevButton = createButton(
                "btn btn-sm btn-secondary",
                "fa fa-chevron-left",
                "Página anterior",
                () => this.goToPage(this.currentPage - 1)
            );

            this.nextButton = createButton(
                "btn btn-sm btn-secondary",
                "fa fa-chevron-right",
                "Página siguiente",
                () => this.goToPage(this.currentPage + 1)
            );

            this.lastButton = createButton(
                "btn btn-sm btn-secondary",
                "fa fa-step-forward",
                "Última página",
                () => this.goToPage(this.totalPages)
            );

            leftGroup.append(
                this.firstButton,
                this.prevButton
            );

            rightGroup.append(
                this.nextButton,
                this.lastButton
            );

            const pageInputGroup = createElement(
                "div",
                "input-group mx-2",
                {
                    width: "150px",
                }
            );

            this.pageInput = createElement(
                "input",
                "form-control form-control-sm",
                {
                    textAlign: "center",
                }
            );

            this.pageInput.type = "number";
            this.pageInput.min = "1";
            this.pageInput.value = "1";

            this.pageInput.setAttribute(
                "aria-label",
                "Número de página"
            );

            this.addListener(
                this.pageInput,
                "change",
                () => {
                    const page = Number.parseInt(
                        this.pageInput.value,
                        10
                    );

                    if (
                        Number.isInteger(page) &&
                        page >= 1 &&
                        page <= this.totalPages
                    ) {
                        this.goToPage(page);
                    } else {
                        this.pageInput.value =
                            String(this.currentPage);
                    }
                }
            );

            this.addListener(
                this.pageInput,
                "keydown",
                (event) => {
                    if (event.key === "Enter") {
                        event.preventDefault();

                        this.pageInput.dispatchEvent(
                            new Event("change")
                        );
                    }
                }
            );

            const totalGroup = createElement(
                "span",
                "input-group-text"
            );

            totalGroup.appendChild(
                document.createTextNode("/ ")
            );

            this.pageIndicator = createElement("span");

            this.pageIndicator.id = "totalPages";
            this.pageIndicator.textContent = "...";

            totalGroup.appendChild(
                this.pageIndicator
            );

            pageInputGroup.append(
                this.pageInput,
                totalGroup
            );

            navbar.append(
                leftGroup,
                pageInputGroup,
                rightGroup
            );

            this.viewer.appendChild(navbar);
        }

        updateNavigation() {
            const documentReady = this.totalPages > 0;

            setDisabled(
                this.firstButton,
                !documentReady || this.currentPage <= 1
            );

            setDisabled(
                this.prevButton,
                !documentReady || this.currentPage <= 1
            );

            setDisabled(
                this.nextButton,
                !documentReady ||
                    this.currentPage >= this.totalPages
            );

            setDisabled(
                this.lastButton,
                !documentReady ||
                    this.currentPage >= this.totalPages
            );

            setDisabled(
                this.pageInput,
                !documentReady
            );

            if (this.pageInput) {
                this.pageInput.value =
                    String(this.currentPage);

                this.pageInput.max =
                    String(Math.max(1, this.totalPages));
            }

            setText(
                this.pageIndicator,
                documentReady ? this.totalPages : "..."
            );

            setDisabled(
                this.zoomInButton,
                !documentReady ||
                    this.currentScale >= MAX_SCALE
            );

            setDisabled(
                this.zoomOutButton,
                !documentReady ||
                    this.currentScale <= MIN_SCALE
            );
        }

        goToPage(pageNumber) {
            if (!this.pdfDoc) {
                return;
            }

            const page = Math.min(
                this.totalPages,
                Math.max(1, pageNumber)
            );

            if (page !== this.currentPage) {
                this.renderPage(page);
            }
        }

        // =====================================================
        // INDICADORES DE CARGA Y ERROR
        // =====================================================

        showLoading() {
            this.hideLoading();

            this.loadingIndicator = createElement(
                "div",
                "loading-indicator text-center py-3"
            );

            const spinner = createElement(
                "div",
                "spinner-border text-primary"
            );

            spinner.setAttribute("role", "status");

            const message = createElement(
                "span",
                "visually-hidden"
            );

            message.textContent = "Cargando página...";

            spinner.appendChild(message);

            this.loadingIndicator.appendChild(spinner);

            this.canvasContainer.prepend(
                this.loadingIndicator
            );
        }

        hideLoading() {
            if (this.loadingIndicator) {
                this.loadingIndicator.remove();

                this.loadingIndicator = null;
            }
        }

        showError(message) {
            this.clearError();

            this.errorIndicator = createElement(
                "div",
                "alert alert-warning"
            );

            this.errorIndicator.setAttribute(
                "role",
                "alert"
            );

            this.errorIndicator.textContent = message;

            this.canvasContainer.prepend(
                this.errorIndicator
            );
        }

        clearError() {
            if (this.errorIndicator) {
                this.errorIndicator.remove();

                this.errorIndicator = null;
            }
        }

        // =====================================================
        // CARGAR DOCUMENTO PDF
        // =====================================================

        async loadPdf() {
            this.showLoading();

            try {
                this.loadingTask =
                    this.pdfjsLib.getDocument({
                        url: this.pdfUrl,

                        // Mitigación para versiones antiguas
                        // de PDF.js.
                        isEvalSupported: false,
                    });

                this.pdfDoc =
                    await this.loadingTask.promise;

                this.totalPages =
                    this.pdfDoc.numPages;

                this.currentPage = 1;

                this.textContentCache.clear();

                this.updateNavigation();

                setDisabled(
                    this.searchInput,
                    false
                );

                setDisabled(
                    this.searchButton,
                    false
                );

                await this.renderPage(1);
            } catch (error) {
                console.error(
                    "Error al cargar el documento PDF:",
                    error
                );

                this.showError(
                    "Error al cargar el documento PDF."
                );
            } finally {
                this.hideLoading();
            }
        }

        // =====================================================
        // RENDERIZAR PÁGINA
        // =====================================================

        async renderPage(pageNumber) {
            if (!this.pdfDoc) {
                return;
            }

            const targetPage = Math.min(
                this.totalPages,
                Math.max(1, pageNumber)
            );

            const sequence = ++this.renderSequence;

            this.currentPage = targetPage;

            this.renderedPage = null;
            this.renderedViewport = null;

            this.clearHighlights();
            this.clearError();
            this.updateNavigation();
            this.showLoading();

            try {
                // Cancelar renderizados anteriores.
                const previousTask = this.renderTask;

                if (previousTask) {
                    previousTask.cancel();

                    try {
                        await previousTask.promise;
                    } catch {
                        // La cancelación es intencional.
                    }
                }

                if (sequence !== this.renderSequence) {
                    return;
                }

                const page = await this.pdfDoc.getPage(
                    targetPage
                );

                if (sequence !== this.renderSequence) {
                    return;
                }

                const viewport = page.getViewport({
                    scale: 1,
                });

                const containerWidth = Math.max(
                    1,
                    this.canvasContainer.clientWidth
                );

                const fitScale =
                    containerWidth / viewport.width;

                const finalScale =
                    fitScale * this.currentScale;

                const scaledViewport =
                    page.getViewport({
                        scale: finalScale,
                    });

                const pixelRatio =
                    window.devicePixelRatio || 1;

                this.canvas.width = Math.ceil(
                    scaledViewport.width * pixelRatio
                );

                this.canvas.height = Math.ceil(
                    scaledViewport.height * pixelRatio
                );

                this.canvas.style.width =
                    `${scaledViewport.width}px`;

                this.canvas.style.height =
                    `${scaledViewport.height}px`;

                this.pageSurface.style.width =
                    `${scaledViewport.width}px`;

                this.pageSurface.style.height =
                    `${scaledViewport.height}px`;

                this.textLayer.style.width =
                    `${scaledViewport.width}px`;

                this.textLayer.style.height =
                    `${scaledViewport.height}px`;

                const context = this.canvas.getContext("2d");

                if (!context) {
                    throw new Error(
                        "No se pudo inicializar el canvas."
                    );
                }

                const task = page.render({
                    canvasContext: context,

                    viewport: scaledViewport,

                    transform:
                        pixelRatio !== 1
                            ? [
                                pixelRatio,
                                0,
                                0,
                                pixelRatio,
                                0,
                                0,
                            ]
                            : null,
                });

                this.renderTask = task;

                try {
                    await task.promise;
                } finally {
                    if (this.renderTask === task) {
                        this.renderTask = null;
                    }
                }

                if (sequence !== this.renderSequence) {
                    return;
                }

                this.renderedPage = targetPage;
                this.renderedViewport = scaledViewport;

                this.hideLoading();

                this.updateNavigation();

                await this.restoreCurrentHighlight(
                    sequence
                );
            } catch (error) {
                if (
                    error?.name === "RenderingCancelledException" ||
                    sequence !== this.renderSequence
                ) {
                    return;
                }

                console.error(
                    "Error al renderizar la página:",
                    error
                );

                this.showError(
                    "Error al renderizar la página. Intente cambiar de página o recargar el visor."
                );
            } finally {
                if (sequence === this.renderSequence) {
                    this.hideLoading();
                }
            }
        }

        // =====================================================
        // CONFIGURAR BÚSQUEDA
        // =====================================================

        setupSearch() {
            this.searchInput =
                document.getElementById("pdfSearchInput");

            this.searchPrev =
                document.getElementById("pdfSearchPrev");

            this.searchNext =
                document.getElementById("pdfSearchNext");

            this.searchResults =
                document.getElementById("pdfSearchResults");

            if (!this.searchInput) {
                return;
            }

            this.searchButton =
                document.getElementById("pdfSearchButton");

            if (!this.searchButton) {
                this.searchButton = createElement(
                    "button",
                    "btn btn-primary ms-1"
                );

                this.searchButton.id = "pdfSearchButton";
                this.searchButton.type = "button";
                this.searchButton.textContent = "Buscar";

                this.searchInput.after(
                    this.searchButton
                );
            }

            this.cancelButton =
                document.getElementById("pdfSearchCancel");

            if (!this.cancelButton) {
                this.cancelButton = createElement(
                    "button",
                    "btn btn-outline-secondary ms-1"
                );

                this.cancelButton.id = "pdfSearchCancel";
                this.cancelButton.type = "button";
                this.cancelButton.textContent = "Cancelar";

                this.searchButton.after(
                    this.cancelButton
                );
            }

            hideElement(this.cancelButton);

            setDisabled(this.searchPrev, true);
            setDisabled(this.searchNext, true);
            setDisabled(this.searchButton, true);
            setDisabled(this.searchInput, true);

            this.addListener(
                this.searchButton,
                "click",
                (event) => {
                    event.preventDefault();

                    this.startSearch();
                }
            );

            this.addListener(
                this.cancelButton,
                "click",
                (event) => {
                    event.preventDefault();

                    this.cancelSearch();
                }
            );

            this.addListener(
                this.searchInput,
                "keydown",
                (event) => {
                    if (event.key === "Enter") {
                        event.preventDefault();

                        if (!this.searchInProgress) {
                            this.startSearch();
                        }
                    }
                }
            );

            this.addListener(
                this.searchPrev,
                "click",
                (event) => {
                    event.preventDefault();

                    if (!this.searchMatches.length) {
                        return;
                    }

                    this.searchMatchIndex =
                        (
                            this.searchMatchIndex -
                            1 +
                            this.searchMatches.length
                        ) % this.searchMatches.length;

                    this.highlightCurrentMatch();
                }
            );

            this.addListener(
                this.searchNext,
                "click",
                (event) => {
                    event.preventDefault();

                    if (!this.searchMatches.length) {
                        return;
                    }

                    this.searchMatchIndex =
                        (
                            this.searchMatchIndex + 1
                        ) % this.searchMatches.length;

                    this.highlightCurrentMatch();
                }
            );
        }

        // =====================================================
        // INICIAR BÚSQUEDA
        // =====================================================

        startSearch() {
            if (
                !this.pdfDoc ||
                !this.searchInput ||
                this.searchInProgress
            ) {
                return;
            }

            const text =
                this.searchInput.value.trim();

            window.clearTimeout(
                this.searchMessageTimer
            );

            if (text.length < 2) {
                setText(
                    this.searchResults,
                    "Ingrese al menos 2 caracteres"
                );

                this.searchMessageTimer =
                    window.setTimeout(() => {
                        if (!this.searchInProgress) {
                            setText(
                                this.searchResults,
                                ""
                            );
                        }
                    }, 3000);

                return;
            }

            this.searchText = text;

            hideElement(this.searchButton);
            showElement(this.cancelButton);

            this.performSearch();
        }

        // =====================================================
        // OBTENER TEXTO DE PÁGINA
        // =====================================================

        async getPageText(pageNumber) {
            if (
                this.textContentCache.has(pageNumber)
            ) {
                return this.textContentCache.get(
                    pageNumber
                );
            }

            const page =
                await this.pdfDoc.getPage(pageNumber);

            const textContent =
                await page.getTextContent();

            const items = textContent.items.filter(
                (item) => typeof item.str === "string"
            );

            const pageText = items
                .map((item) => item.str)
                .join(" ");

            const result = {
                items,
                pageText,
            };

            this.textContentCache.set(
                pageNumber,
                result
            );

            return result;
        }

        // =====================================================
        // BÚSQUEDA POR LOTES
        // =====================================================

        async performSearch() {
            const sequence = ++this.searchSequence;

            const originalPage = this.currentPage;

            this.searchActive = true;
            this.searchInProgress = true;

            this.searchMatches = [];
            this.searchMatchIndex = -1;

            this.clearHighlights();

            setDisabled(this.searchPrev, true);
            setDisabled(this.searchNext, true);

            setText(
                this.searchResults,
                "Buscando..."
            );

            const regex = new RegExp(
                escapeRegExp(this.searchText),
                "gi"
            );

            let failedPages = 0;

            try {
                for (
                    let startPage = 1;
                    startPage <= this.totalPages;
                    startPage += SEARCH_BATCH_SIZE
                ) {
                    if (
                        sequence !== this.searchSequence
                    ) {
                        return;
                    }

                    const endPage = Math.min(
                        startPage + SEARCH_BATCH_SIZE - 1,
                        this.totalPages
                    );

                    for (
                        let pageNumber = startPage;
                        pageNumber <= endPage;
                        pageNumber++
                    ) {
                        if (
                            sequence !== this.searchSequence
                        ) {
                            return;
                        }

                        try {
                            const pageData =
                                await this.getPageText(
                                    pageNumber
                                );

                            if (
                                sequence !==
                                this.searchSequence
                            ) {
                                return;
                            }

                            regex.lastIndex = 0;

                            let match;

                            while (
                                (match = regex.exec(
                                    pageData.pageText
                                )) !== null
                            ) {
                                this.searchMatches.push({
                                    page: pageNumber,
                                    index: match.index,
                                    length: match[0].length,
                                });
                            }
                        } catch {
                            failedPages++;
                        }

                        await waitForNextTask();
                    }

                    if (
                        sequence !== this.searchSequence
                    ) {
                        return;
                    }

                    const progress = Math.round(
                        (
                            endPage /
                            this.totalPages
                        ) * 100
                    );

                    setText(
                        this.searchResults,
                        `Buscando... (${progress}%)`
                    );

                    await waitForNextTask();
                }

                if (
                    sequence !== this.searchSequence
                ) {
                    return;
                }

                this.searchInProgress = false;

                if (this.searchMatches.length > 0) {
                    this.searchMatchIndex = 0;

                    setDisabled(
                        this.searchPrev,
                        false
                    );

                    setDisabled(
                        this.searchNext,
                        false
                    );

                    await this.highlightCurrentMatch();
                } else {
                    this.searchActive = false;

                    setText(
                        this.searchResults,
                        failedPages
                            ? "No se encontraron coincidencias en las páginas disponibles"
                            : "No se encontraron coincidencias"
                    );

                    hideElement(this.cancelButton);
                    showElement(this.searchButton);

                    if (
                        this.currentPage !== originalPage
                    ) {
                        await this.renderPage(
                            originalPage
                        );
                    }
                }
            } catch (error) {
                if (
                    sequence !== this.searchSequence
                ) {
                    return;
                }

                console.error(
                    "Error durante la búsqueda:",
                    error
                );

                this.searchInProgress = false;
                this.searchActive = false;

                setText(
                    this.searchResults,
                    "No se pudo completar la búsqueda"
                );

                hideElement(this.cancelButton);
                showElement(this.searchButton);
            }
        }

        // =====================================================
        // CANCELAR Y LIMPIAR BÚSQUEDA
        // =====================================================

        cancelSearch() {
            this.searchSequence++;

            this.searchInProgress = false;
            this.searchActive = false;

            this.searchMatches = [];
            this.searchMatchIndex = -1;
            this.searchText = "";

            window.clearTimeout(
                this.searchMessageTimer
            );

            if (this.searchInput) {
                this.searchInput.value = "";
            }

            hideElement(this.cancelButton);
            showElement(this.searchButton);

            setDisabled(this.searchPrev, true);
            setDisabled(this.searchNext, true);

            setText(this.searchResults, "");

            this.clearHighlights();
        }

        clearHighlights() {
            if (this.textLayer) {
                this.textLayer.replaceChildren();
            }
        }

        // =====================================================
        // MOSTRAR RESULTADO ACTUAL
        // =====================================================

        async highlightCurrentMatch() {
            if (
                !this.searchActive ||
                this.searchMatchIndex < 0 ||
                this.searchMatchIndex >=
                    this.searchMatches.length
            ) {
                return;
            }

            const match =
                this.searchMatches[
                    this.searchMatchIndex
                ];

            if (
                match.page < 1 ||
                match.page > this.totalPages
            ) {
                return;
            }

            setText(
                this.searchResults,
                `${this.searchMatchIndex + 1} de ${this.searchMatches.length}`
            );

            if (
                this.renderedPage !== match.page ||
                !this.renderedViewport
            ) {
                await this.renderPage(match.page);
            } else {
                await this.highlightTextInPage(
                    match,
                    this.renderSequence
                );
            }
        }

        async restoreCurrentHighlight(
            renderSequence
        ) {
            if (
                !this.searchActive ||
                this.searchMatchIndex < 0
            ) {
                return;
            }

            const match =
                this.searchMatches[
                    this.searchMatchIndex
                ];

            if (
                match &&
                match.page === this.renderedPage
            ) {
                await this.highlightTextInPage(
                    match,
                    renderSequence
                );
            }
        }

        // =====================================================
        // RESALTAR TEXTO EN EL PDF
        // =====================================================

        async highlightTextInPage(
            match,
            renderSequence
        ) {
            const searchSequence =
                this.searchSequence;

            this.clearHighlights();

            if (
                !this.renderedViewport ||
                this.renderedPage !== match.page
            ) {
                return;
            }

            try {
                const pageData =
                    await this.getPageText(
                        match.page
                    );

                if (
                    renderSequence !==
                        this.renderSequence ||
                    searchSequence !==
                        this.searchSequence ||
                    !this.searchActive ||
                    this.searchMatches[
                        this.searchMatchIndex
                    ] !== match
                ) {
                    return;
                }

                const viewport =
                    this.renderedViewport;

                const matchEnd =
                    match.index + match.length;

                let charIndex = 0;
                let firstHighlightTop = null;

                for (const item of pageData.items) {
                    const itemStart = charIndex;

                    const itemEnd =
                        itemStart + item.str.length;

                    const overlapStart = Math.max(
                        match.index,
                        itemStart
                    );

                    const overlapEnd = Math.min(
                        matchEnd,
                        itemEnd
                    );

                    if (
                        overlapEnd > overlapStart &&
                        item.str.length > 0
                    ) {
                        const transform =
                            this.pdfjsLib.Util.transform(
                                viewport.transform,
                                item.transform
                            );

                        const fontHeight = Math.max(
                            1,
                            Math.hypot(
                                transform[2],
                                transform[3]
                            )
                        );

                        const totalWidth =
                            Math.abs(
                                item.width *
                                viewport.scale
                            );

                        const characterWidth =
                            totalWidth /
                            item.str.length;

                        const relativeStart =
                            overlapStart - itemStart;

                        const highlightedLength =
                            overlapEnd - overlapStart;

                        const left =
                            transform[4] +
                            (
                                relativeStart *
                                characterWidth
                            );

                        const top =
                            transform[5] - fontHeight;

                        const width = Math.max(
                            2,
                            highlightedLength *
                            characterWidth
                        );

                        const height =
                            fontHeight * 1.2;

                        const highlight =
                            createElement(
                                "div",
                                "search-highlight current",
                                {
                                    position: "absolute",
                                    background:
                                        "rgba(255, 255, 0, 0.4)",
                                    border:
                                        "2px solid #ff8c00",
                                    borderRadius: "3px",
                                    pointerEvents: "none",
                                    zIndex: "100",
                                    boxShadow:
                                        "0 0 10px rgba(255, 140, 0, 0.7)",
                                    left: `${left}px`,
                                    top: `${top}px`,
                                    width: `${width}px`,
                                    height: `${height}px`,
                                }
                            );

                        this.textLayer.appendChild(
                            highlight
                        );

                        if (
                            firstHighlightTop === null
                        ) {
                            firstHighlightTop = top;
                        }
                    }

                    charIndex =
                        itemEnd + 1;

                    if (
                        charIndex >= matchEnd
                    ) {
                        break;
                    }
                }

                if (firstHighlightTop !== null) {
                    this.canvasContainer.scrollTop =
                        Math.max(
                            0,
                            firstHighlightTop -
                                (
                                    this.canvasContainer
                                        .clientHeight / 3
                                )
                        );
                } else {
                    this.canvasContainer.scrollTop =
                        viewport.height / 3;
                }
            } catch (error) {
                if (
                    renderSequence !==
                        this.renderSequence ||
                    searchSequence !==
                        this.searchSequence
                ) {
                    return;
                }

                console.error(
                    "Error al resaltar el resultado:",
                    error
                );
            }
        }

        // =====================================================
        // CONFIGURAR ZOOM
        // =====================================================

        setupZoom() {
            this.zoomInButton =
                document.getElementById("zoomIn");

            this.zoomOutButton =
                document.getElementById("zoomOut");

            this.addListener(
                this.zoomInButton,
                "click",
                (event) => {
                    event.preventDefault();

                    if (!this.pdfDoc) {
                        return;
                    }

                    if (
                        this.currentScale < MAX_SCALE
                    ) {
                        this.currentScale = Math.min(
                            MAX_SCALE,
                            this.currentScale + ZOOM_STEP
                        );

                        this.renderPage(
                            this.currentPage
                        );
                    }
                }
            );

            this.addListener(
                this.zoomOutButton,
                "click",
                (event) => {
                    event.preventDefault();

                    if (!this.pdfDoc) {
                        return;
                    }

                    if (
                        this.currentScale > MIN_SCALE
                    ) {
                        this.currentScale = Math.max(
                            MIN_SCALE,
                            this.currentScale - ZOOM_STEP
                        );

                        this.renderPage(
                            this.currentPage
                        );
                    }
                }
            );

            this.updateNavigation();
        }

        // =====================================================
        // CONTROL DE ACCIONES Y TECLADO
        // =====================================================

        preventUnwantedActions() {
            this.addListener(
                this.container,
                "contextmenu",
                (event) => {
                    event.preventDefault();
                }
            );

            this.addListener(
                this.container,
                "dragstart",
                (event) => {
                    event.preventDefault();
                }
            );

            this.addListener(
                this.container,
                "mouseenter",
                () => {
                    this.pointerInsideViewer = true;
                }
            );

            this.addListener(
                this.container,
                "mouseleave",
                () => {
                    this.pointerInsideViewer = false;
                }
            );

            this.addListener(
                document,
                "keydown",
                (event) => {
                    if (
                        !this.isEventInViewer(event)
                    ) {
                        return;
                    }

                    const key =
                        String(event.key).toLowerCase();

                    const modifier =
                        event.ctrlKey || event.metaKey;

                    // Evitar impresión dentro del visor.
                    if (
                        modifier &&
                        key === "p"
                    ) {
                        event.preventDefault();

                        return;
                    }

                    // Evitar guardado desde el visor.
                    if (
                        modifier &&
                        key === "s"
                    ) {
                        event.preventDefault();

                        return;
                    }

                    // Buscar dentro del PDF.
                    if (
                        modifier &&
                        key === "f" &&
                        this.searchInput
                    ) {
                        event.preventDefault();

                        this.searchInput.focus();

                        return;
                    }

                    // No interferir con campos editables.
                    const target = event.target;

                    if (
                        target instanceof Element &&
                        target.closest(
                            "input, textarea, select, [contenteditable='true']"
                        )
                    ) {
                        return;
                    }

                    if (!this.pdfDoc || modifier) {
                        return;
                    }

                    // Página anterior.
                    if (
                        event.key === "ArrowLeft" ||
                        event.key === "ArrowUp"
                    ) {
                        if (
                            this.currentPage > 1
                        ) {
                            event.preventDefault();

                            this.goToPage(
                                this.currentPage - 1
                            );
                        }

                        return;
                    }

                    // Página siguiente.
                    if (
                        event.key === "ArrowRight" ||
                        event.key === "ArrowDown"
                    ) {
                        if (
                            this.currentPage <
                            this.totalPages
                        ) {
                            event.preventDefault();

                            this.goToPage(
                                this.currentPage + 1
                            );
                        }
                    }
                }
            );
        }

        isEventInViewer(event) {
            const target = event.target;

            if (!(target instanceof Node)) {
                return false;
            }

            const controls = [
                this.searchInput,
                this.searchPrev,
                this.searchNext,
                this.searchButton,
                this.cancelButton,
                this.zoomInButton,
                this.zoomOutButton,
            ];

            const insideControls = controls.some(
                (element) =>
                    element &&
                    element.contains(target)
            );

            return (
                this.container.contains(target) ||
                insideControls ||
                (
                    this.pointerInsideViewer &&
                    (
                        target === document.body ||
                        target === document.documentElement
                    )
                )
            );
        }

        // =====================================================
        // LIBERAR RECURSOS
        // =====================================================

        async destroy() {
            this.renderSequence++;
            this.searchSequence++;

            this.abortController.abort();

            window.clearTimeout(
                this.searchMessageTimer
            );

            if (this.renderTask) {
                this.renderTask.cancel();

                try {
                    await this.renderTask.promise;
                } catch {
                    // Cancelación intencional.
                }

                this.renderTask = null;
            }

            if (this.loadingTask) {
                try {
                    await this.loadingTask.destroy();
                } catch {
                    // Liberación del documento.
                }

                this.loadingTask = null;
            }

            this.pdfDoc = null;

            this.textContentCache.clear();

            delete this.container.dataset.pdfInitialized;
        }
    }

    // =========================================================
    // INICIALIZACIÓN AUTOMÁTICA
    // =========================================================

    function initializePdfViewer() {
        const container =
            document.getElementById(
                "pdfViewerContainer"
            );

        // El archivo puede cargarse en todo el website,
        // pero solamente se ejecuta en la página del visor.
        if (!container) {
            return;
        }

        if (!container.dataset.pdfUrl) {
            return;
        }

        // Evitar inicializaciones duplicadas.
        if (
            container.dataset.pdfInitialized === "1"
        ) {
            return;
        }

        container.dataset.pdfInitialized = "1";

        const viewer =
            new CopierPdfViewer(container);

        viewer.initialize();

        window.addEventListener(
            "pagehide",
            (event) => {
                if (!event.persisted) {
                    viewer.destroy();
                }
            },
            { once: true }
        );
    }

    // Compatible con la carga normal y diferida
    // de los assets de Odoo 20.
    if (document.readyState === "loading") {
        document.addEventListener(
            "DOMContentLoaded",
            initializePdfViewer,
            { once: true }
        );
    } else {
        initializePdfViewer();
    }
})();