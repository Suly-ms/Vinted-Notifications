<script setup lang="ts">
import { computed } from 'vue'
import BrandPicker from '@/components/BrandPicker.vue'
import type { BuilderOptions, QueryForm } from '@/lib/types'

// The search form. Field names match search_builder.parse_form on the server.
const form = defineModel<QueryForm>({ required: true })
const props = defineProps<{ options: BuilderOptions; prefix: string }>()

const currency = computed(() => props.options.domains.find((d) => d.tld === form.value.domain)?.currency ?? '')
const id = (name: string) => `${props.prefix}-${name}`
const countriesLabel = computed(() => (form.value.seller_countries.length ? form.value.seller_countries.join(', ') : 'all'))
</script>

<template>
  <div class="grid gap-x-6 gap-y-2 md:grid-cols-3">
    <fieldset class="fieldset md:col-span-3">
      <legend class="fieldset-legend">Search on</legend>
      <div class="flex flex-wrap gap-x-6 gap-y-2">
        <label v-for="source in options.sources" :key="source.name" class="flex cursor-pointer items-center gap-2">
          <input v-model="form.sources" type="checkbox" class="checkbox checkbox-primary checkbox-sm" :value="source.name" />
          <span class="font-medium">{{ source.label }}</span>
          <span v-if="source.setup_error" class="badge badge-warning badge-sm tooltip" :data-tip="source.setup_error">
            <i class="bi bi-exclamation-triangle"></i> not configured
          </span>
        </label>
      </div>
    </fieldset>

    <fieldset class="fieldset md:col-span-2">
      <legend class="fieldset-legend">Keywords</legend>
      <label class="input w-full">
        <i class="bi bi-search opacity-50"></i>
        <input :id="id('search_text')" v-model="form.search_text" type="text" class="grow" maxlength="200" placeholder="e.g. nike air max" />
      </label>
      <p class="label">eBay searches need keywords.</p>
    </fieldset>
    <fieldset class="fieldset">
      <legend class="fieldset-legend">Vinted site</legend>
      <select :id="id('domain')" v-model="form.domain" class="select w-full">
        <option v-for="domain in options.domains" :key="domain.tld" :value="domain.tld">
          {{ domain.country }} (vinted.{{ domain.tld }})
        </option>
      </select>
    </fieldset>

    <fieldset class="fieldset md:col-span-2">
      <legend class="fieldset-legend">Brands <span class="font-normal text-base-content/60">(Vinted only)</span></legend>
      <BrandPicker v-model="form.brands" :domain="form.domain" :input-id="id('brand')" />
    </fieldset>
    <fieldset class="fieldset">
      <legend class="fieldset-legend">eBay site</legend>
      <select :id="id('ebay_marketplace')" v-model="form.ebay_marketplace" class="select w-full">
        <option v-for="market in options.ebay_marketplaces" :key="market.id" :value="market.id">
          {{ market.site }} ({{ market.currency }})
        </option>
      </select>
    </fieldset>

    <fieldset class="fieldset md:col-span-3">
      <legend class="fieldset-legend">Price ({{ currency }})</legend>
      <div class="join w-full max-w-md">
        <input
          v-model="form.price_from"
          type="text"
          inputmode="decimal"
          class="input join-item w-full"
          aria-label="Minimum price"
          placeholder="Min"
          pattern="\d+([.,]\d{1,2})?"
        />
        <span class="join-item flex items-center border border-base-300 bg-base-200 px-3">–</span>
        <input
          v-model="form.price_to"
          type="text"
          inputmode="decimal"
          class="input join-item w-full"
          aria-label="Maximum price"
          placeholder="Max"
          pattern="\d+([.,]\d{1,2})?"
        />
      </div>
      <p class="label whitespace-normal">
        The price range uses the Vinted site's currency. Max applies to the total: Vinted price + buyer protection
        fee (shipping chosen at checkout); eBay price + cheapest shipping.
      </p>
    </fieldset>

    <fieldset class="fieldset md:col-span-3">
      <legend class="fieldset-legend">Title must contain <span class="font-normal text-base-content/60">(optional)</span></legend>
      <input
        :id="id('required_words')"
        v-model="form.required_words"
        type="text"
        class="input w-full"
        maxlength="600"
        placeholder="e.g. 3600 — separate several words with commas, all must appear"
      />
      <p class="label whitespace-normal">
        Keyword searches are broad: this keeps only listings whose title contains every word (case and accents ignored).
      </p>
    </fieldset>

    <fieldset class="fieldset md:col-span-3">
      <legend class="fieldset-legend">Title must not contain <span class="font-normal text-base-content/60">(optional)</span></legend>
      <input
        :id="id('excluded_words')"
        v-model="form.excluded_words"
        type="text"
        class="input w-full"
        maxlength="600"
        placeholder="e.g. ventirad, cooler, fan, box — separate words with commas"
      />
      <p class="label whitespace-normal">
        Banwords for this search only: listings whose title contains any of these words are skipped. Your global
        banwords (My settings) still apply.
      </p>
    </fieldset>

    <fieldset class="fieldset md:col-span-3">
      <legend class="fieldset-legend">Condition <span class="font-normal text-base-content/60">(none = all)</span></legend>
      <div class="flex flex-wrap gap-2">
        <label
          v-for="condition in options.conditions"
          :key="condition.id"
          class="btn btn-sm"
          :class="form.status_ids.includes(condition.id) ? 'btn-primary' : 'btn-outline'"
        >
          <input v-model="form.status_ids" type="checkbox" class="hidden" :value="condition.id" />
          {{ condition.label }}
        </label>
      </div>
    </fieldset>

    <details class="collapse-arrow collapse border border-base-300 bg-base-200/50 md:col-span-3" :open="form.seller_countries.length > 0">
      <summary class="collapse-title text-sm font-semibold">
        Seller countries <span class="font-normal text-base-content/60">({{ countriesLabel }})</span>
      </summary>
      <div class="collapse-content">
        <p class="mb-3 text-xs text-base-content/60">
          Vinted and eBay already show sellers from other countries who ship to you. Tick countries to keep only those
          sellers; leave all unticked to keep everyone.
        </p>
        <div class="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
          <label v-for="country in options.seller_countries" :key="country.code" class="flex cursor-pointer items-center gap-2 text-sm">
            <input v-model="form.seller_countries" type="checkbox" class="checkbox checkbox-sm" :value="country.code" />
            {{ country.country }}
          </label>
        </div>
      </div>
    </details>

    <fieldset class="fieldset md:col-span-2">
      <legend class="fieldset-legend">Name <span class="font-normal text-base-content/60">(optional)</span></legend>
      <input :id="id('name')" v-model="form.query_name" type="text" class="input w-full" maxlength="100" placeholder="Shown in the search list" />
    </fieldset>
  </div>
</template>
