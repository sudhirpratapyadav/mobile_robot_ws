import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, QoSReliabilityPolicy, QoSHistoryPolicy
from sensor_msgs.msg import Image, Imu
from nav_msgs.msg import Odometry
from cv_bridge import CvBridge
import cv2


# T265 publishes on BEST_EFFORT reliability — must match or subscription gets nothing
SENSOR_QOS = QoSProfile(
    reliability=QoSReliabilityPolicy.BEST_EFFORT,
    history=QoSHistoryPolicy.KEEP_LAST,
    depth=1,
)


class T265Reader(Node):
    def __init__(self):
        super().__init__('t265_reader')
        self.bridge = CvBridge()

        self.create_subscription(
            Image, '/t265/fisheye1/image_raw', self.fisheye1_cb, SENSOR_QOS)
        self.create_subscription(
            Image, '/t265/fisheye2/image_raw', self.fisheye2_cb, SENSOR_QOS)
        self.create_subscription(
            Imu, '/t265/imu', self.imu_cb, SENSOR_QOS)
        self.create_subscription(
            Odometry, '/t265/odom/sample', self.odom_cb, SENSOR_QOS)

        self.get_logger().info('T265Reader started — waiting for data...')

    def fisheye1_cb(self, msg: Image):
        img = self.bridge.imgmsg_to_cv2(msg, desired_encoding='mono8')
        cv2.imshow('Fisheye Left', img)
        cv2.waitKey(1)

    def fisheye2_cb(self, msg: Image):
        img = self.bridge.imgmsg_to_cv2(msg, desired_encoding='mono8')
        cv2.imshow('Fisheye Right', img)
        cv2.waitKey(1)

    def imu_cb(self, msg: Imu):
        a = msg.linear_acceleration
        g = msg.angular_velocity
        self.get_logger().info(
            f'IMU  accel=({a.x:+.3f}, {a.y:+.3f}, {a.z:+.3f}) m/s²'
            f'  gyro=({g.x:+.3f}, {g.y:+.3f}, {g.z:+.3f}) rad/s',
            throttle_duration_sec=1.0,
        )

    def odom_cb(self, msg: Odometry):
        p = msg.pose.pose.position
        self.get_logger().info(
            f'Pose  x={p.x:+.3f}  y={p.y:+.3f}  z={p.z:+.3f}',
            throttle_duration_sec=1.0,
        )


def main(args=None):
    rclpy.init(args=args)
    node = T265Reader()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        cv2.destroyAllWindows()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
