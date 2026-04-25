/**
 * Create one RTCPeerConnection, receive video, open a cmd_vel DataChannel.
 * SDP offer is POSTed to /api/webrtc/offer; the server answers synchronously.
 */

export type PeerHandles = {
  pc: RTCPeerConnection;
  videoStream: MediaStream;
  cmdChannel: RTCDataChannel;
};

export async function openPeer(signalUrl: string = "/api/webrtc/offer"): Promise<PeerHandles> {
  const pc = new RTCPeerConnection({
    iceServers: [],
    bundlePolicy: "max-bundle",
  });

  // Receive video only
  pc.addTransceiver("video", { direction: "recvonly" });

  // cmd_vel: unreliable, unordered. No retransmits — stale packets are poison.
  const cmdChannel = pc.createDataChannel("cmdvel", {
    ordered: false,
    maxRetransmits: 0,
  });

  const videoStream = new MediaStream();
  pc.ontrack = (ev) => {
    ev.streams[0]?.getTracks().forEach((t) => videoStream.addTrack(t));
  };

  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);

  const resp = await fetch(signalUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sdp: pc.localDescription!.sdp,
      type: pc.localDescription!.type,
    }),
  });
  if (!resp.ok) throw new Error(`signaling failed: ${resp.status}`);
  const answer = await resp.json();
  await pc.setRemoteDescription(answer);

  return { pc, videoStream, cmdChannel };
}
