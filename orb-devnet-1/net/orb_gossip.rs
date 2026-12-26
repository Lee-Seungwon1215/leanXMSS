// Isolated GossipSub transport. TCP on a separate loopback port is only used
// for the genesis equality check, negotiated listen port, and per-vote ACK.
#[cfg(feature = "orb-gossip")]
mod orb_gossip {
    use super::E;
    use futures::StreamExt;
    use libp2p::gossipsub::{
        self, Event, IdentTopic, MessageAcceptance, MessageAuthenticity, MessageId, ValidationMode,
    };
    use libp2p::{Multiaddr, PeerId, Swarm, SwarmBuilder, swarm::SwarmEvent};
    use lighthouse_network::types::{
        GossipEncoding, GossipKind, GossipTopic, PubsubMessage, SnappyTransform,
    };
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpStream;
    use types::{ChainSpec, ForkContext, Hash256, SingleAttestationIzar, Slot, SubnetId};

    pub(super) struct Link {
        swarm: Swarm<gossipsub::Behaviour<SnappyTransform>>,
        context: ForkContext,
        topic: IdentTopic,
        pending: Option<(MessageId, PeerId)>,
    }

    impl Link {
        pub(super) async fn new(
            control: &mut TcpStream,
            sender: bool,
            spec: &ChainSpec,
            slot: Slot,
            genesis_validators_root: Hash256,
        ) -> Self {
            let context = ForkContext::new::<E>(slot, genesis_validators_root, spec);
            let topic = IdentTopic::new(
                GossipTopic::new(
                    GossipKind::Attestation(SubnetId::from(0)),
                    GossipEncoding::SSZSnappy,
                    context.current_fork_digest(),
                )
                .to_string(),
            );
            let domain = spec.message_domain_valid_snappy;
            let config = gossipsub::ConfigBuilder::default()
                .max_transmit_size(spec.max_message_size())
                .validate_messages()
                .validation_mode(ValidationMode::Anonymous)
                .flood_publish(true) // send to the one subscribed peer without waiting for graft
                .message_id_fn(move |m| {
                    // Lighthouse config::gossipsub_config, Altair and later.
                    let topic_bytes = m.topic.as_str().as_bytes();
                    let mut bytes = domain.to_vec();
                    bytes.extend_from_slice(&(topic_bytes.len() as u64).to_le_bytes());
                    bytes.extend_from_slice(topic_bytes);
                    bytes.extend_from_slice(&m.data);
                    MessageId::from(&ethereum_hashing::hash(&bytes)[..20])
                })
                .build()
                .unwrap();
            let transform =
                SnappyTransform::new(spec.max_payload_size as usize, spec.max_compressed_len());
            let mut behaviour = gossipsub::Behaviour::<SnappyTransform>::new_with_transform(
                MessageAuthenticity::Anonymous,
                config,
                transform,
            )
            .unwrap();
            assert!(behaviour.subscribe(&topic).unwrap());
            let mut swarm = SwarmBuilder::with_new_identity()
                .with_tokio()
                .with_tcp(
                    libp2p::tcp::Config::default().nodelay(true),
                    libp2p::noise::Config::new,
                    libp2p::yamux::Config::default,
                )
                .unwrap()
                .with_behaviour(|_| behaviour)
                .unwrap()
                .with_swarm_config(|cfg| {
                    cfg.with_idle_connection_timeout(std::time::Duration::from_secs(150))
                })
                .build();
            if sender {
                let port = control.read_u16().await.unwrap();
                let addr = format!("/ip4/127.0.0.1/tcp/{port}")
                    .parse::<Multiaddr>()
                    .unwrap();
                swarm.dial(addr).unwrap();
                loop {
                    match swarm.select_next_some().await {
                        SwarmEvent::Behaviour(Event::Subscribed { topic: t, .. })
                            if t == topic.hash() =>
                        {
                            break;
                        }
                        SwarmEvent::OutgoingConnectionError { error, .. } => panic!("{error:?}"),
                        _ => {}
                    }
                }
            } else {
                swarm
                    .listen_on("/ip4/127.0.0.1/tcp/0".parse().unwrap())
                    .unwrap();
                loop {
                    if let SwarmEvent::NewListenAddr { mut address, .. } =
                        swarm.select_next_some().await
                    {
                        let Some(libp2p::multiaddr::Protocol::Tcp(port)) = address.pop() else {
                            panic!("non-TCP address")
                        };
                        assert_eq!(address.to_string(), "/ip4/127.0.0.1");
                        control.write_u16(port).await.unwrap();
                        break;
                    }
                }
            }
            println!(
                "ORB_PEER sender={sender} transport=gossipsub topic={topic} peer={}",
                swarm.local_peer_id()
            );
            Self {
                swarm,
                context,
                topic,
                pending: None,
            }
        }

        pub(super) async fn send_wait_ack(
            &mut self,
            s: &mut TcpStream,
            vote: &SingleAttestationIzar,
        ) -> u8 {
            let msg =
                PubsubMessage::<E>::AttestationIzar(Box::new((SubnetId::from(0), vote.clone())));
            let topics = msg.topics(GossipEncoding::SSZSnappy, &self.context);
            assert_eq!(topics.len(), 1);
            assert_eq!(topics[0].to_string(), self.topic.to_string());
            let data = msg.encode(GossipEncoding::SSZSnappy);
            self.swarm
                .behaviour_mut()
                .publish(self.topic.clone(), data)
                .unwrap();
            loop {
                tokio::select! {
                    ack = s.read_u8() => return ack.unwrap(),
                    _ = self.swarm.select_next_some() => {}
                }
            }
        }

        pub(super) async fn receive(&mut self) -> SingleAttestationIzar {
            assert!(self.pending.is_none());
            loop {
                if let SwarmEvent::Behaviour(Event::Message {
                    message,
                    message_id,
                    propagation_source,
                }) = self.swarm.select_next_some().await
                {
                    assert_eq!(message.topic, self.topic.hash());
                    let msg =
                        PubsubMessage::<E>::decode(&message.topic, &message.data, &self.context)
                            .unwrap();
                    let PubsubMessage::AttestationIzar(boxed) = msg else {
                        panic!("wrong gossip message type")
                    };
                    let (subnet, vote) = *boxed;
                    assert_eq!(subnet, SubnetId::from(0));
                    self.pending = Some((message_id, propagation_source));
                    return vote;
                }
            }
        }

        pub(super) fn accept(&mut self) {
            let (id, source) = self.pending.take().unwrap();
            assert!(self.swarm.behaviour_mut().report_message_validation_result(
                &id,
                &source,
                MessageAcceptance::Accept,
            ));
        }
    }
}

mod orb_wire {
    use ssz::{Decode as _, Encode as _};
    use std::time::Duration;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    use tokio::net::TcpStream;
    use tokio::time::timeout;
    use types::{ChainSpec, Hash256, SingleAttestationIzar, Slot};

    pub(super) struct Wire {
        control: TcpStream,
        #[cfg(feature = "orb-gossip")]
        link: Option<Box<super::orb_gossip::Link>>,
    }

    const MAX_WAIT: Duration = Duration::from_secs(150);

    impl Wire {
        pub(super) async fn open(
            socket: std::net::TcpStream,
            sender: bool,
            spec: &ChainSpec,
            slot: Slot,
            root: Hash256,
        ) -> Self {
            socket.set_nonblocking(true).unwrap();
            let control = TcpStream::from_std(socket).unwrap();
            let requested = std::env::var("ORB_TRANSPORT").unwrap_or_else(|_| "ssz".to_string());
            assert!(matches!(requested.as_str(), "gossipsub" | "ssz"));
            #[cfg(feature = "orb-gossip")]
            {
                let mut control = control;
                let link = if requested == "gossipsub" {
                    let new = super::orb_gossip::Link::new(&mut control, sender, spec, slot, root);
                    Some(Box::new(
                        timeout(MAX_WAIT, new).await.expect("peer setup timeout"),
                    ))
                } else {
                    None
                };
                Self { control, link }
            }
            #[cfg(not(feature = "orb-gossip"))]
            {
                let _ = (sender, spec, slot, root);
                assert_eq!(requested, "ssz", "build with orb-gossip to use GossipSub");
                Self { control }
            }
        }

        pub(super) fn transport(&self) -> &'static str {
            #[cfg(feature = "orb-gossip")]
            if self.link.is_some() {
                return "gossipsub";
            }
            "ssz"
        }

        pub(super) async fn send_wait_ack(&mut self, vote: &SingleAttestationIzar) {
            let ack = timeout(MAX_WAIT, async {
                #[cfg(feature = "orb-gossip")]
                if let Some(gossip) = self.link.as_mut() {
                    return gossip.send_wait_ack(&mut self.control, vote).await;
                }
                self.control.write_all(&vote.as_ssz_bytes()).await.unwrap();
                self.control.read_u8().await.unwrap()
            })
            .await
            .expect("missing vote ACK");
            assert_eq!(ack, 1);
        }

        pub(super) async fn receive(&mut self, len: usize) -> SingleAttestationIzar {
            timeout(MAX_WAIT, async {
                #[cfg(feature = "orb-gossip")]
                if let Some(gossip) = self.link.as_mut() {
                    return gossip.receive().await;
                }
                let mut bytes = vec![0; len];
                self.control.read_exact(&mut bytes).await.unwrap();
                SingleAttestationIzar::from_ssz_bytes(&bytes).unwrap()
            })
            .await
            .expect("missing vote")
        }

        pub(super) async fn accept(&mut self) {
            #[cfg(feature = "orb-gossip")]
            if let Some(gossip) = self.link.as_mut() {
                gossip.accept();
            }
            self.control.write_u8(1).await.unwrap();
        }
    }
}
