import { render, screen, within } from "@testing-library/react";
import { App } from "./App";

vi.mock("../pages/NewDownloadPage", () => ({ NewDownloadPage: () => <div>new download page</div> }));
vi.mock("../pages/QueuePage", () => ({ QueuePage: () => <div>queue page</div> }));
vi.mock("../pages/LibraryPage", () => ({ LibraryPage: () => <div>library page</div> }));
vi.mock("../pages/SettingsPage", () => ({ SettingsPage: () => <div>settings page</div> }));
vi.mock("../components/BackendStatus", () => ({
  BackendStatus: () => <div>Backend online</div>,
}));
vi.mock("../components/StartupStorageWarning", () => ({
  StartupStorageWarning: () => null,
}));

describe("App header branding", () => {
  it("shows the Subtract logo, no old brand text, navigation and backend status", () => {
    render(<App />);

    const banner = screen.getByRole("banner");
    const logo = within(banner).getByRole("img", { name: "Subtract" });
    // Vite inlines small SVGs as data URIs; a file URL is also acceptable.
    expect(logo.getAttribute("src")).toMatch(/^data:image\/svg\+xml|subtract-logo.*\.svg/);
    expect(logo).toHaveAttribute("width", "1947");
    expect(logo).toHaveAttribute("height", "373");
    expect(logo).toHaveClass("brand-logo");

    expect(within(banner).queryByText(/Downloader/)).not.toBeInTheDocument();

    const nav = within(banner).getByRole("navigation", { name: "Primary" });
    expect(within(nav).getAllByRole("link")).toHaveLength(4);
    for (const name of ["New Download", "Queue", "Library", "Settings"]) {
      expect(within(nav).getByRole("link", { name })).toBeInTheDocument();
    }
    expect(within(banner).getByText("Backend online")).toBeInTheDocument();
  });
});
