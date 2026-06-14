/**
 * "Search Atta" command (PRD F6, M3) — the hotkey entry point.
 *
 * A thin client: it shells out to `atta search "<text>" --json --limit 20`
 * (never shell-interpolated — execFile via useExec) and renders images[] as a
 * List. With the daemon up the CLI uses the warm socket and results feel instant;
 * with it down the CLI falls back to its in-process path (slower; the spinner
 * shows). Thumbnails/detail/collections (#031) and actions (#032) build on this.
 */
import { getPreferenceValues, List, showToast, Toast } from "@raycast/api";
import { useExec } from "@raycast/utils";
import { useEffect, useState } from "react";

import { AttaImage, SearchPayload, attaErrorMessage, basename, resolveAttaPath } from "./atta";

interface Preferences {
  attaPath: string;
}

const MIN_QUERY = 2;
const DEBOUNCE_MS = 250;

export default function Command() {
  const { attaPath } = getPreferenceValues<Preferences>();
  const bin = resolveAttaPath(attaPath);

  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  useEffect(() => {
    const handle = setTimeout(() => setQuery(searchText.trim()), DEBOUNCE_MS);
    return () => clearTimeout(handle);
  }, [searchText]);

  const ready = query.length >= MIN_QUERY;
  const { isLoading, data, error } = useExec<SearchPayload>(
    bin,
    ["search", query, "--json", "--limit", "20"],
    {
      execute: ready,
      parseOutput: ({ stdout }) => JSON.parse(stdout) as SearchPayload,
      keepPreviousData: true,
    },
  );

  useEffect(() => {
    if (error) {
      showToast({
        style: Toast.Style.Failure,
        title: "atta search failed",
        message: attaErrorMessage(error, bin),
      });
    }
  }, [error, bin]);

  const images: AttaImage[] = data?.images ?? [];

  return (
    <List
      isLoading={isLoading}
      onSearchTextChange={setSearchText}
      searchBarPlaceholder="Search your images (繁中 or English)…"
      throttle
    >
      {!ready ? (
        <List.EmptyView
          title="Type to search"
          description="Describe what's in the image — 黑貓日曆, a red sports car…"
        />
      ) : images.length === 0 && !isLoading ? (
        <List.EmptyView title="No results" description={`Nothing matched “${query}”.`} />
      ) : (
        images.map((image) => (
          <List.Item
            key={image.id}
            title={image.caption ?? basename(image.path)}
            subtitle={image.path}
            accessories={[{ text: image.score.toFixed(3) }]}
          />
        ))
      )}
    </List>
  );
}
