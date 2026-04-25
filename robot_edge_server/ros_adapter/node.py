"""
ROS Adaptation Layer entry point.

Starts rclpy in a background daemon thread. Creates the bridge node,
registers all subscribers and action clients, then spins forever.

This module is the ONLY place rclpy.init() is called.
No FastAPI, no HTTP, no auth — pure ROS.
"""
import asyncio
import logging
import threading

logger = logging.getLogger(__name__)

# Set to True only if rclpy is importable
ROS_AVAILABLE = False
try:
    import rclpy as _probe  # noqa: F401
    ROS_AVAILABLE = True
except ImportError:
    logger.warning("rclpy not found — running in offline mode (no robot connection)")


def start(loop: asyncio.AbstractEventLoop):
    """
    Start the ROS adapter in a background daemon thread.
    loop: the asyncio event loop used by FastAPI — passed to subscribers
          so they can put events onto the queue thread-safely.
    """
    if not ROS_AVAILABLE:
        logger.warning("ROS adapter skipped — rclpy not available")
        return

    t = threading.Thread(target=_ros_thread, args=(loop,), daemon=True, name="ros-adapter")
    t.start()
    logger.info("ROS adapter thread started")


def _ros_thread(loop: asyncio.AbstractEventLoop):
    try:
        import rclpy
        from rclpy.node import Node
        from ros_adapter.topics import register_subscribers
        from ros_adapter.actions import init_clients

        if not rclpy.ok():
            rclpy.init()

        node = Node("husky_edge_bridge")
        logger.info("ROS node 'husky_edge_bridge' created")

        # Wire up subscribers (put events onto bus) and action clients
        register_subscribers(node, loop)
        init_clients(node, loop)

        logger.info("ROS adapter spinning...")
        try:
            rclpy.spin(node)
        except Exception as e:
            logger.warning(f"ROS spin error: {e}")
        finally:
            try:
                node.destroy_node()
            except Exception:
                pass

    except Exception as e:
        logger.error(f"ROS adapter thread failed: {e} — robot will stay offline")
