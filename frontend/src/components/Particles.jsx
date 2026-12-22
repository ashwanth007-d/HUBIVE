import { useEffect, useRef } from 'react'

export default function Particles() {
  const canvasRef = useRef(null)

  useEffect(() => {
    const canvas = canvasRef.current
    const ctx = canvas.getContext('2d')
    let animationFrameId
    let particles = []
    
    // Config
    const particleCount = 100
    const mouseDistance = 250
    const particleSpeed = 1.5
    
    // Mouse state
    let mouse = { x: null, y: null }

    const handleMouseMove = (e) => {
      mouse.x = e.clientX
      mouse.y = e.clientY
    }
    
    const handleMouseLeave = () => {
      mouse.x = null
      mouse.y = null
    }

    const handleMouseClick = () => {
      if (mouse.x == null || mouse.y == null) return
      
      for (let i = 0; i < particles.length; i++) {
        const p = particles[i]
        const dx = p.x - mouse.x
        const dy = p.y - mouse.y
        const distance = Math.sqrt(dx * dx + dy * dy)
        
        // If particle is somewhat near the cursor, blow it away
        if (distance < mouseDistance * 1.5) {
          const forceDirectionX = dx / distance
          const forceDirectionY = dy / distance
          
          // Explosion force
          p.vx = forceDirectionX * (Math.random() * 15 + 10)
          p.vy = forceDirectionY * (Math.random() * 15 + 10)
        }
      }
    }

    const resize = () => {
      canvas.width = window.innerWidth
      canvas.height = window.innerHeight
      initParticles()
    }

    class Particle {
      constructor() {
        this.x = Math.random() * canvas.width
        this.y = Math.random() * canvas.height
        this.vx = (Math.random() - 0.5) * particleSpeed
        this.vy = (Math.random() - 0.5) * particleSpeed
        this.radius = Math.random() * 2 + 1
        this.baseVx = this.vx
        this.baseVy = this.vy
      }

      update() {
        // Friction - slows down the explosion over time
        this.vx *= 0.92
        this.vy *= 0.92

        // Gently restore natural movement speed
        this.vx += (this.baseVx - this.vx) * 0.05
        this.vy += (this.baseVy - this.vy) * 0.05

        // Mouse interaction (follow)
        if (mouse.x != null && mouse.y != null) {
          const dx = mouse.x - this.x
          const dy = mouse.y - this.y
          const distance = Math.sqrt(dx * dx + dy * dy)
          
          if (distance < mouseDistance) {
            const forceDirectionX = dx / distance
            const forceDirectionY = dy / distance
            const force = (mouseDistance - distance) / mouseDistance
            
            // Pull particles towards mouse
            this.vx -= forceDirectionX * force * 0.8
            this.vy -= forceDirectionY * force * 0.8
          }
        }

        // Move
        this.x += this.vx
        this.y += this.vy

        // Bounce off edges
        if (this.x < 0) { this.x = 0; this.vx *= -1; this.baseVx *= -1 }
        if (this.x > canvas.width) { this.x = canvas.width; this.vx *= -1; this.baseVx *= -1 }
        if (this.y < 0) { this.y = 0; this.vy *= -1; this.baseVy *= -1 }
        if (this.y > canvas.height) { this.y = canvas.height; this.vy *= -1; this.baseVy *= -1 }
      }

      draw() {
        ctx.beginPath()
        ctx.arc(this.x, this.y, this.radius, 0, Math.PI * 2)
        ctx.fillStyle = 'rgba(28, 28, 28, 0.2)' // Slightly darker black dots
        ctx.fill()
      }
    }

    const initParticles = () => {
      particles = []
      for (let i = 0; i < particleCount; i++) {
        particles.push(new Particle())
      }
    }

    const animate = () => {
      ctx.clearRect(0, 0, canvas.width, canvas.height)
      
      for (let i = 0; i < particles.length; i++) {
        particles[i].update()
        particles[i].draw()
      }
      
      animationFrameId = requestAnimationFrame(animate)
    }

    window.addEventListener('resize', resize)
    window.addEventListener('mousemove', handleMouseMove)
    window.addEventListener('mouseleave', handleMouseLeave)
    window.addEventListener('click', handleMouseClick)
    
    resize()
    animate()

    return () => {
      window.removeEventListener('resize', resize)
      window.removeEventListener('mousemove', handleMouseMove)
      window.removeEventListener('mouseleave', handleMouseLeave)
      window.removeEventListener('click', handleMouseClick)
      cancelAnimationFrame(animationFrameId)
    }
  }, [])

  return (
    <canvas
      ref={canvasRef}
      className="fixed inset-0 pointer-events-none z-0"
      style={{ opacity: 0.7 }}
    />
  )
}
