// copier_company/static/src/js/copier_list.js

(function () {
    'use strict';

    const CONTAINER_SELECTOR = '.copier-list-container';
    const VIEW_PREFERENCE = 'copierViewPreference';

    // =====================================================
    // PREFERENCIA DE VISUALIZACIÓN
    // =====================================================

    function getSavedView() {
        try {
            return window.localStorage.getItem(VIEW_PREFERENCE) === 'kanban'
                ? 'kanban'
                : 'list';
        } catch {
            return 'list';
        }
    }

    function saveView(mode) {
        try {
            window.localStorage.setItem(VIEW_PREFERENCE, mode);
        } catch {
            // Permitir el cambio de vista aunque localStorage esté bloqueado.
        }
    }

    // =====================================================
    // VISTA LISTA / TARJETAS
    // =====================================================

    function initViewToggle(container) {
        const btnList = container.querySelector('#btn-list-view');
        const btnKanban = container.querySelector('#btn-kanban-view');
        const listView = container.querySelector('#list-view');
        const kanbanView = container.querySelector('#kanban-view');

        if (!btnList || !btnKanban || !listView || !kanbanView) {
            return;
        }

        function toggleView(mode) {
            const isKanban = mode === 'kanban';

            listView.style.display = isKanban ? 'none' : '';

            // Mantener la cuadrícula responsive de Bootstrap.
            kanbanView.style.display = isKanban ? '' : 'none';

            btnList.classList.toggle('active', !isKanban);
            btnKanban.classList.toggle('active', isKanban);

            btnList.setAttribute(
                'aria-pressed',
                String(!isKanban)
            );

            btnKanban.setAttribute(
                'aria-pressed',
                String(isKanban)
            );

            saveView(isKanban ? 'kanban' : 'list');
        }

        btnList.addEventListener('click', function () {
            toggleView('list');
        });

        btnKanban.addEventListener('click', function () {
            toggleView('kanban');
        });

        toggleView(getSavedView());
    }

    // =====================================================
    // FILTROS DEL CATÁLOGO
    // =====================================================

    function initFilters(container) {
        const form = container.querySelector('#filter-form');

        if (!form) {
            return;
        }

        function submitFilters() {
            if (typeof form.requestSubmit === 'function') {
                form.requestSubmit();
            } else {
                form.submit();
            }
        }

        form.querySelectorAll('select').forEach(function (select) {
            select.addEventListener('change', submitFilters);
        });

        const availableCheckbox = form.querySelector(
            '#show-available-only'
        );

        if (availableCheckbox) {
            availableCheckbox.addEventListener('change', function () {
                availableCheckbox.value = availableCheckbox.checked
                    ? 'on'
                    : 'off';

                submitFilters();
            });
        }

        // La búsqueda funciona de forma nativa con Enter
        // o mediante el botón Buscar.
    }

    // =====================================================
    // FLUJO DE RESERVA
    // =====================================================

    function initReserveFlow(container) {
        const modal = container.querySelector('#reserveModal');
        const form = container.querySelector('#reserveForm');

        if (!modal || !form) {
            return;
        }

        let selectedMachineId = null;

        container.querySelectorAll('.reserve-btn').forEach(function (button) {
            button.addEventListener('click', function (event) {
                const machineId = button.dataset.machineId;

                if (!machineId || !/^[1-9]\d*$/.test(machineId)) {
                    selectedMachineId = null;

                    form.removeAttribute('action');

                    event.preventDefault();
                    event.stopPropagation();

                    return;
                }

                selectedMachineId = machineId;

                form.setAttribute(
                    'action',
                    '/stock-maquinas/' + machineId + '/reserve'
                );

                // El modal se abre mediante los atributos
                // data-bs-toggle y data-bs-target del XML.
                // No se descarga Bootstrap desde un CDN.
            });
        });

        form.addEventListener('submit', function (event) {
            if (!selectedMachineId) {
                event.preventDefault();
            }
        });
    }

    // =====================================================
    // INICIALIZACIÓN EXCLUSIVA DEL CATÁLOGO
    // =====================================================

    function init() {
        const container = document.querySelector(CONTAINER_SELECTOR);

        // No ejecutar ninguna función si estamos en otra página.
        // Evitar también la inicialización duplicada.

        if (
            !container ||
            container.dataset.copierListInitialized === '1'
        ) {
            return;
        }

        container.dataset.copierListInitialized = '1';

        initViewToggle(container);
        initFilters(container);
        initReserveFlow(container);
    }

    // =====================================================
    // INICIO
    // =====================================================

    if (document.readyState === 'loading') {
        document.addEventListener(
            'DOMContentLoaded',
            init,
            { once: true }
        );
    } else {
        init();
    }

})();