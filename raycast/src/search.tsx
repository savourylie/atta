/**
 * "Search Atta" command (PRD F6, M3) — the hotkey entry point.
 *
 * A thin client: it shells out to `atta search "<text>" --json --limit 20`
 * (never shell-interpolated — execFile via useExec) and renders the §7.3 JSON.
 * Images render with native file-path thumbnails and a toggleable detail pane;
 * collections render as their own section, never interleaved (§7.2). With the
 * daemon up the CLI uses the warm socket and results feel instant; with it down
 * the CLI falls back in-process (slower; the spinner shows). Result actions are
 * formalized in #032.
 */
import {
  Action,
  ActionPanel,
  Clipboard,
  Icon,
  List,
  getPreferenceValues,
  showToast,
  Toast,
} from "@raycast/api";
import { useExec } from "@raycast/utils";
import { useEffect, useState } from "react";

import {
  AttaCollection,
  AttaImage,
  SearchPayload,
  attaErrorMessage,
  basename,
  resolveAttaPath,
} from "./atta";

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
  const [showingDetail, setShowingDetail] = useState(false);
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
  const collections: AttaCollection[] = data?.collections ?? [];

  const toggleDetail = (
    <Action
      title={showingDetail ? "Hide Details" : "Show Details"}
      icon={Icon.Sidebar}
      shortcut={{ modifiers: ["cmd"], key: "i" }}
      onAction={() => setShowingDetail((v) => !v)}
    />
  );

  function imageActions(image: AttaImage) {
    return (
      <ActionPanel>
        {/* Enter = Open in the default app (F7). */}
        <Action.Open title="Open" target={image.path} />
        <Action.ToggleQuickLook shortcut={{ modifiers: ["cmd"], key: "y" }} />
        <Action.ShowInFinder path={image.path} />
        <Action.CopyToClipboard
          title="Copy Path"
          content={image.path}
          shortcut={{ modifiers: ["cmd", "shift"], key: "c" }}
        />
        <Action
          title="Copy File"
          icon={Icon.Clipboard}
          shortcut={{ modifiers: ["cmd", "shift"], key: "f" }}
          // Copies the file itself (not the path) — paste into Figma/Slack/etc.
          // This is the documented substitute for "拖進其他 app" (Raycast can't drag out).
          onAction={async () => {
            await Clipboard.copy({ file: image.path });
            await showToast({ style: Toast.Style.Success, title: "Copied file to clipboard" });
          }}
        />
        {toggleDetail}
      </ActionPanel>
    );
  }

  return (
    <List
      isLoading={isLoading}
      isShowingDetail={showingDetail && images.length > 0}
      onSearchTextChange={setSearchText}
      searchBarPlaceholder="Search your images (繁中 or English)…"
      throttle
    >
      {!ready ? (
        <List.EmptyView
          title="Type to search"
          description="Describe what's in the image — 黑貓日曆, a red sports car…"
        />
      ) : images.length === 0 && collections.length === 0 && !isLoading ? (
        <List.EmptyView title="No results" description={`Nothing matched “${query}”.`} />
      ) : (
        <>
          <List.Section title="Images" subtitle={images.length ? String(images.length) : undefined}>
            {images.map((image) => (
              <List.Item
                key={`i${image.id}`}
                icon={{ source: image.path }}
                title={image.caption ?? basename(image.path)}
                subtitle={showingDetail ? undefined : image.path}
                accessories={showingDetail ? undefined : [{ text: image.score.toFixed(3) }]}
                quickLook={{ path: image.path, name: image.caption ?? basename(image.path) }}
                detail={<ImageDetail image={image} />}
                actions={imageActions(image)}
              />
            ))}
          </List.Section>
          {collections.length > 0 && (
            <List.Section title="Collections" subtitle={String(collections.length)}>
              {collections.map((collection) => (
                <List.Item
                  key={`c${collection.id}`}
                  icon={Icon.Folder}
                  title={collection.title ?? basename(collection.path)}
                  subtitle={collection.summary ?? collection.path}
                  actions={
                    <ActionPanel>
                      <Action.Open title="Open Folder" target={collection.path} />
                      <Action.ShowInFinder path={collection.path} />
                      <Action.CopyToClipboard
                        title="Copy Path"
                        content={collection.path}
                        shortcut={{ modifiers: ["cmd", "shift"], key: "c" }}
                      />
                    </ActionPanel>
                  }
                />
              ))}
            </List.Section>
          )}
        </>
      )}
    </List>
  );
}

function ImageDetail({ image }: { image: AttaImage }) {
  const dims = image.width && image.height ? `${image.width} × ${image.height}` : "—";
  return (
    <List.Item.Detail
      markdown={`![preview](${image.path})`}
      metadata={
        <List.Item.Detail.Metadata>
          <List.Item.Detail.Metadata.Label title="Caption" text={image.caption ?? "—"} />
          {image.tags.length > 0 && (
            <List.Item.Detail.Metadata.TagList title="Tags">
              {image.tags.map((tag) => (
                <List.Item.Detail.Metadata.TagList.Item key={tag} text={tag} />
              ))}
            </List.Item.Detail.Metadata.TagList>
          )}
          {image.collection?.title && (
            <List.Item.Detail.Metadata.Label title="Collection" text={image.collection.title} />
          )}
          <List.Item.Detail.Metadata.Label title="Dimensions" text={dims} />
          <List.Item.Detail.Metadata.Label title="Score" text={image.score.toFixed(4)} />
          <List.Item.Detail.Metadata.Separator />
          <List.Item.Detail.Metadata.Label title="Path" text={image.path} />
        </List.Item.Detail.Metadata>
      }
    />
  );
}
