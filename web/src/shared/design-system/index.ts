// shadcn/ui components (ui/, added with `npx shadcn@latest add <name>`), styled by tokens.css.
export { Alert, AlertDescription, AlertTitle } from "./ui/alert";
export { Avatar, AvatarFallback, AvatarImage } from "./ui/avatar";
export { Badge } from "./ui/badge";
export { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "./ui/dialog";
export { Button } from "./ui/button";
export { Input } from "./ui/input";
export {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "./ui/dropdown-menu";
export { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./ui/select";
export { Skeleton } from "./ui/skeleton";
export { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "./ui/table";
export { Tabs, TabsContent, TabsList, TabsTrigger } from "./ui/tabs";

// Ours, built on them where they fit.
export { StatusBadge, type Status } from "./components/StatusBadge";
export { CopyButton } from "./components/CopyButton";
export { Command } from "./components/Command";
export { RewardChip } from "./components/RewardChip";
export { PromptBox } from "./components/PromptBox";
export { CodeBlock } from "./components/CodeBlock";
export { CodeViewer, saveText, type CodeFile, type CodeViewerCopy } from "./code-viewer";
export { Pager, type PagerCopy } from "./components/Pager";
export { DiscordIcon, GitHubIcon, PythonIcon, XIcon } from "./components/BrandIcons";
export { PagePitch, type PagePitchProps } from "./components/PagePitch";
export { AnimatedNumber } from "./components/AnimatedNumber";
