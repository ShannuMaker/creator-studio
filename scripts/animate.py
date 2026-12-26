import cv2
import numpy as np

def create_whiteboard_video(image_path, output_video="output/silent_animation.mp4", fps=30):
    img = cv2.imread(image_path)
    if img is None:
        raise FileNotFoundError(f"Could not find {image_path}")

    height, width, _ = img.shape
    canvas = np.ones((height, width, 3), dtype=np.uint8) * 255

    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)

    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    out = cv2.VideoWriter(output_video, fourcc, fps, (width, height))

    step_speed = 15
    point_counter = 0

    for contour in contours:
        for i in range(1, len(contour)):
            pt1 = tuple(contour[i - 1][0])
            pt2 = tuple(contour[i][0])
            cv2.line(canvas, pt1, pt2, (0, 0, 0), thickness=2)
            point_counter += 1

            if point_counter % step_speed == 0:
                frame = canvas.copy()
                cv2.circle(frame, pt2, 6, (0, 0, 255), -1)
                out.write(frame)

    for alpha in np.linspace(0, 1, fps * 2):
        blended = cv2.addWeighted(img, alpha, canvas, 1 - alpha, 0)
        out.write(blended)

    for _ in range(fps * 2):
        out.write(img)

    out.release()
    print(f"Saved silent animation to {output_video}")

if __name__ == "__main__":
    create_whiteboard_video("assets/drawing.png")
