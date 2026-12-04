let dataPromise;

export function loadDenverData() {
  dataPromise ??= fetch(new URL('./denver.json', import.meta.url)).then(response => {
    if (!response.ok) throw new Error(`Denver data returned HTTP ${response.status}`);
    return response.json();
  });
  return dataPromise;
}
