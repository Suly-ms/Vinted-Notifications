// Search builder: brand autocomplete (backed by /api/brands), brand chips and currency label.
// All dynamic text is inserted with textContent: brand names come from Vinted.
(function () {
    'use strict';

    const DEBOUNCE_MS = 300;

    function formatCount(count) {
        if (count >= 1e6) return (count / 1e6).toFixed(1).replace(/\.0$/, '') + 'M items';
        if (count >= 1e3) return Math.round(count / 1e3) + 'k items';
        return count + ' items';
    }

    function initBuilder(root) {
        const domainSelect = root.querySelector('.builder-domain');
        const input = root.querySelector('.brand-input');
        const suggestions = root.querySelector('.brand-suggestions');
        const chips = root.querySelector('.brand-chips');
        const currencyLabel = root.querySelector('.currency-label');
        let timer = null;
        let requestId = 0;

        function selectedBrandIds() {
            return Array.from(chips.querySelectorAll('input[name="brands"]')).map(
                (hidden) => JSON.parse(hidden.value).id
            );
        }

        function hideSuggestions() {
            suggestions.classList.add('d-none');
            suggestions.replaceChildren();
        }

        function addBrand(brand) {
            if (selectedBrandIds().includes(brand.id)) return;
            const chip = document.createElement('span');
            chip.className = 'badge bg-secondary brand-chip';
            chip.appendChild(document.createTextNode(brand.title + ' '));
            const hidden = document.createElement('input');
            hidden.type = 'hidden';
            hidden.name = 'brands';
            hidden.value = JSON.stringify({id: brand.id, title: brand.title});
            chip.appendChild(hidden);
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'btn-close btn-close-white ms-1 brand-remove';
            remove.style.fontSize = '.55rem';
            remove.setAttribute('aria-label', 'Remove ' + brand.title);
            chip.appendChild(remove);
            chips.appendChild(chip);
        }

        function showMessage(text) {
            const item = document.createElement('div');
            item.className = 'list-group-item small text-muted';
            item.textContent = text;
            suggestions.replaceChildren(item);
            suggestions.classList.remove('d-none');
        }

        function showSuggestions(brands) {
            if (!brands.length) {
                showMessage('No brand found');
                return;
            }
            const taken = selectedBrandIds();
            const items = brands.map((brand) => {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'list-group-item list-group-item-action d-flex justify-content-between';
                button.disabled = taken.includes(brand.id);
                const title = document.createElement('span');
                title.textContent = brand.title;
                const count = document.createElement('small');
                count.className = 'text-muted';
                count.textContent = formatCount(brand.item_count);
                button.append(title, count);
                button.addEventListener('click', () => {
                    addBrand(brand);
                    input.value = '';
                    hideSuggestions();
                    input.focus();
                });
                return button;
            });
            suggestions.replaceChildren(...items);
            suggestions.classList.remove('d-none');
        }

        function lookup() {
            const keyword = input.value.trim();
            if (keyword.length < 2) {
                hideSuggestions();
                return;
            }
            const current = ++requestId;
            const params = new URLSearchParams({q: keyword, domain: domainSelect.value});
            showMessage('Searching…');
            fetch('/api/brands?' + params.toString())
                .then((response) => response.json())
                .then((data) => {
                    if (current !== requestId) return; // a newer search is running
                    if (data.error) showMessage(data.error);
                    else showSuggestions(data.brands || []);
                })
                .catch(() => {
                    if (current === requestId) showMessage('Brand search is unavailable right now.');
                });
        }

        input.addEventListener('input', () => {
            clearTimeout(timer);
            timer = setTimeout(lookup, DEBOUNCE_MS);
        });

        // Enter picks the first suggestion instead of submitting the form.
        input.addEventListener('keydown', (event) => {
            if (event.key === 'Enter') {
                event.preventDefault();
                const first = suggestions.querySelector('button:not([disabled])');
                if (first) first.click();
            } else if (event.key === 'Escape') {
                hideSuggestions();
            }
        });

        chips.addEventListener('click', (event) => {
            if (event.target.classList.contains('brand-remove')) {
                event.target.closest('.brand-chip').remove();
            }
        });

        domainSelect.addEventListener('change', () => {
            const option = domainSelect.selectedOptions[0];
            currencyLabel.textContent = option.dataset.currency;
            hideSuggestions();
        });

        document.addEventListener('click', (event) => {
            if (!root.contains(event.target)) hideSuggestions();
        });
    }

    document.querySelectorAll('.query-builder').forEach(initBuilder);
})();
