import { render, screen, within } from "@testing-library/react";
import { App } from "./App";

vi.mock("../pages/NewDownloadPage", () => ({ NewDownloadPage: () => <h1>New Download</h1> }));
vi.mock("../pages/QueuePage", () => ({ QueuePage: () => null }));
vi.mock("../pages/LibraryPage", () => ({ LibraryPage: () => null }));
vi.mock("../pages/SettingsPage", () => ({ SettingsPage: () => null }));
vi.mock("../components/BackendStatus", () => ({
  BackendStatus: () => <span>Backend online</span>,
}));
vi.mock("../components/StartupStorageWarning", () => ({ StartupStorageWarning: () => null }));

describe("App header logo", () => {
  it("shows the Subtract logo with primary navigation intact", () => {
    render(<App />);

    const header = screen.getByRole("banner");
    const logo = within(header).getByRole("img", { name: "Subtract" });
    expect(logo.tagName).toBe("IMG");
    expect(logo).toHaveAttribute("src");
    expect(logo).toHaveAttribute("width", "1947");
    expect(logo).toHaveAttribute("height", "373");
    expect(within(header).queryByText("Downloader")).not.toBeInTheDocument();

    const nav = within(header).getByRole("navigation", { name: "Primary" });
    for (const name of ["New Download", "Queue", "Library", "Settings"]) {
      expect(within(nav).getByRole("link", { name })).toBeInTheDocument();
    }
    expect(within(header).getByText("Backend online")).toBeInTheDocument();
  });
});
