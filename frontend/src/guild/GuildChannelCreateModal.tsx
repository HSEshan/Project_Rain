import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { FiHash, FiVolume2 } from "react-icons/fi";
import Modal from "../shared/Modal";
import { Button } from "../shared/Button";
import { Input } from "../shared/Input";
import { errorText } from "../shared/errors";
import { useGuildDialogs } from "./guildDialogs";
import { saveChannel } from "../shared/channelQueries";
import { ChannelType } from "../shared/types";
import { postCreateGuildChannel } from "./apiClient";

const OPTIONS = [
  {
    type: ChannelType.GUILD_TEXT,
    label: "Text",
    hint: "Messages and history",
    Icon: FiHash,
  },
  {
    type: ChannelType.GUILD_VOICE,
    label: "Voice",
    hint: "Live audio on the SFU",
    Icon: FiVolume2,
  },
];

export default function GuildChannelCreateModal() {
  const { channelModalGuildId, setChannelModalGuildId } = useGuildDialogs();
  const navigate = useNavigate();
  const nameRef = useRef<HTMLInputElement>(null);
  const [type, setType] = useState<ChannelType>(ChannelType.GUILD_TEXT);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState("");

  const handleClose = () => {
    setChannelModalGuildId(null);
    setType(ChannelType.GUILD_TEXT);
    setError("");
    setIsLoading(false);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const input = nameRef.current;
    const name = input?.value.trim();
    if (!name || !channelModalGuildId) return;

    setIsLoading(true);
    setError("");
    try {
      const res = await postCreateGuildChannel(channelModalGuildId, {
        name,
        type,
      });
      void saveChannel(res.data);
      if (nameRef.current !== input) return;
      const guildId = channelModalGuildId;
      handleClose();
      navigate(`/guild/${guildId}/channel/${res.data.id}`);
    } catch (err) {
      if (nameRef.current !== input) return;
      setError(errorText(err, "Could not create that channel."));
      setIsLoading(false);
    }
  };

  return (
    <Modal
      isOpen={!!channelModalGuildId}
      onClose={handleClose}
      title="Create a channel"
    >
      <form onSubmit={handleSubmit} className="space-y-5">
        <div className="grid grid-cols-2 gap-2.5">
          {OPTIONS.map((option) => (
            <button
              key={option.type}
              type="button"
              aria-pressed={type === option.type}
              onClick={() => setType(option.type)}
              disabled={isLoading}
              className={`flex flex-col items-start gap-1 rounded-control border p-3.5 text-left transition-colors ${
                type === option.type
                  ? "border-fog bg-line text-white"
                  : "border-line bg-surface text-fog hover:border-line-strong"
              }`}
            >
              <option.Icon
                size={17}
                className={type === option.type ? "text-white" : ""}
              />
              <span className="text-sm font-medium">{option.label}</span>
              <span className="text-[11px] text-fog">{option.hint}</span>
            </button>
          ))}
        </div>

        <Input
          label="Channel name"
          name="channel-name"
          ref={nameRef}
          placeholder="new-channel"
          required
          disabled={isLoading}
          autoFocus
        />

        {error && (
          <p role="alert" className="rounded-control border border-danger/25 bg-danger/10 px-3.5 py-2.5 text-sm text-danger">
            {error}
          </p>
        )}

        <div className="flex gap-3">
          <Button type="button" onClick={handleClose} disabled={isLoading} full>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={isLoading} full>
            {isLoading ? "Creating…" : "Create channel"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
