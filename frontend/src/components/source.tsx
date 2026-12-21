/** Where customers come from. One spelling each, so the "By source" figures in Insights add up. */
export const SOURCES = ["Walk-in", "Phone call", "Website", "Social media", "Referral", "Advertisement", "Event", "Other"];

/** Suggestions for a free-text Source box: <input list={SOURCE_LIST} /> with <SourceSuggestions /> beside it. */
export const SOURCE_LIST = "lead-sources";
export const SourceSuggestions = () => (
  <datalist id={SOURCE_LIST}>{SOURCES.map((s) => <option key={s} value={s} />)}</datalist>
);
