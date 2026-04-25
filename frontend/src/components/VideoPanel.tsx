import { useEffect, useRef } from "react";

type Props = { stream: MediaStream | null };

export function VideoPanel({ stream }: Props) {
  const ref = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (ref.current && stream) {
      ref.current.srcObject = stream;
    }
  }, [stream]);

  return <video ref={ref} className="fpv-video" autoPlay playsInline muted />;
}
